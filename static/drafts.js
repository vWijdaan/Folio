/* A tab owns one server-side opening and at most one unacknowledged write. */
(() => {
  "use strict";

  const tab = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");

  async function request(activation, path, method = "GET", fields) {
    const headers = { "X-Folio-Tab": tab, "Content-Type": "application/json" };
    if (activation) headers["X-Folio-Activation"] = activation;
    const response = await fetch("/api/" + path, {
      headers, method, body: JSON.stringify(fields), signal: AbortSignal.timeout(60000),
    });
    const result = await response.json();
    if (!response.ok) {
      throw Object.assign(new Error(result.error || response.statusText), {
        status: response.status, result,
      });
    }
    return result;
  }

  class Draft {
    edit = 0;
    persisted = 0;
    bodyEdit = 0;
    paused = false;
    question = null;
    unknown = null;

    constructor(note, raw) {
      this.base = note;
      this.raw = raw;
      this.controls = { folder: note.folder, tags: note.tags, pinned: note.pinned };
    }

    get dirty() { return this.edit !== this.persisted; }

    capture(ui) {
      const { id, kind, revision } = this.base;
      // A metadata edit shouldn't round-trip untouched prose through the DOM.
      const body = this.bodyEdit > this.persisted || this.raw
        ? ui.body()
        : kind === "note" ? this.base.body : JSON.stringify(this.base.board);
      return {
        id, kind, revision, edit: this.edit, ...this.controls,
        title: ui.title(), body,
      };
    }

    acknowledge(fields, note) {
      this.persisted = fields.edit;
      this.base = note;
      // Later edits may include another pin, move or tag change.
      for (const key of Object.keys(this.controls)) {
        if (this.controls[key] === fields[key]) this.controls[key] = note[key];
      }
    }
  }

  window.FolioDrafts = class {
    #ui;
    #library;
    #item = null;
    #draft = null;
    #timer;
    #operation = 0;
    #opening = 0;
    #navigation = 0;
    #transition = null;
    #writing = null;
    #checking = false;
    #suspended = false;
    #recheck = false;

    constructor(ui) {
      this.#ui = ui;
      window.addEventListener("beforeunload", event => {
        if (this.#draft?.dirty || this.#writing || ui.pending()) {
          event.preventDefault();
          event.returnValue = "";
        }
      });
    }

    get library() { return this.#library; }
    get note() { return this.#draft?.base ?? this.#item; }
    get raw() { return !!this.#draft?.raw; }
    get editable() { return !!this.#draft; }
    get controls() { return this.#draft?.controls ?? this.note; }
    get #activation() { return this.#library?.activation; }

    async start() {
      this.#update(await request(null, "bootstrap"));
      this.#replace(null);
      const first = this.library.notes[0];
      if (first) await this.open(first.id);
      setInterval(() => this.#refresh(), 2000);
    }

    #update(library) {
      this.#library = library;
      this.#ui.library();
    }

    // The only operation which replaces the editing surface and its revision.
    #replace(note, raw = false, preserve = false) {
      clearTimeout(this.#timer);
      this.#ui.dismiss();
      this.#recheck = false;
      this.#draft = note && !note.error && !note.in_trash ? new Draft(note, raw) : null;
      this.#item = this.#draft ? null : note;
      this.#ui.indicator("");
      this.#ui.render(preserve);
    }

    change(body = false, controls = null) {
      const draft = this.#draft;
      if (!draft) return;
      draft.edit++;
      if (body) draft.bodyEdit = draft.edit;
      if (controls) {
        Object.assign(draft.controls, controls);
        this.#ui.meta();
      }
      if (draft.question) {
        draft.question = null;
        this.#ui.dismiss();
      }
      clearTimeout(this.#timer);
      if (draft.paused || this.#suspended || draft.unknown) return;
      this.#ui.indicator("Saving…");
      this.#timer = setTimeout(() => this.save(), 420);
    }

    async #ask(question) {
      const draft = this.#draft;
      const missing = question.result.conflict === "missing";
      const other = missing ? "discard" : "reload";
      const answer = await this.#ui.ask({
        title: missing ? "Original missing" : "File changed on disk",
        desc: `${draft.base.id} ${missing ? "is no longer here" : "changed outside this draft"}. ` +
          "Save a separate copy to keep your edits.",
        confirm: "Save a copy", alternate: missing ? "Discard and return to library" : "Reload",
      });
      if (!answer || draft !== this.#draft || draft.question !== question ||
          this.#suspended || draft.edit !== question.fields.edit) return;
      draft.question = null;
      this.#run({
        ...question.fields, action: answer === true ? "copy" : other,
        question: question.fields.operation, operation: ++this.#operation,
      });
    }

    async save(explicit = false) {
      if (this.#transition) return false;
      if (explicit) this.#ui.commit();
      clearTimeout(this.#timer);
      const draft = this.#draft;
      if (this.#suspended) {
        if (explicit) this.#offerReturn();
        return false;
      }
      if (!draft?.dirty) {
        if (explicit && !this.#writing && !this.#ui.pending()) await this.rebuild();
        return true;
      }
      if (this.#writing) return this.#writing;
      if (draft.unknown) {
        if (explicit) return this.#run(draft.unknown);
        return false;
      }
      if (draft.paused && !explicit) return false;
      if (draft.question) {
        this.#ask(draft.question);
        return false;
      }
      draft.paused = false;
      return this.#run({ ...draft.capture(this.#ui), operation: ++this.#operation });
    }

    async rebuild() {
      if (this.#transition || !await this.#drain()) return;
      const activation = this.#activation;
      try {
        const reply = await request(activation, "build", "POST", {});
        if (activation !== this.#activation) return;
        this.#ui.toast(reply.archive_error ? "Archive stale: " + reply.archive_error : "Archive rebuilt");
        await this.#refresh();
      } catch (error) {
        if (activation === this.#activation) this.#ui.toast(error.message);
      }
    }

    #run(fields) {
      const draft = this.#draft;
      const removing = draft.base.tags.some(tag => !fields.tags.includes(tag));
      // A choice or token removal can replace the body, unlike an ordinary save.
      const lock = !!fields.action || removing;
      if (lock) this.#ui.lock(true);
      this.#ui.indicator("Saving…");
      this.#writing = this.#submit(draft, fields, removing).finally(() => {
        this.#writing = null;
        if (lock) this.#ui.lock(false);
      });
      return this.#writing;
    }

    async #submit(draft, fields, removing) {
      const activation = this.#activation;
      let reply;
      try {
        if (!draft.unknown) {
          try {
            reply = await request(activation, "notes", "PUT", fields);
          } catch (error) {
            if (error.status) throw error;
            // Ruling 26: a lost acknowledgement is not permission to retry.
            draft.unknown = fields;
          }
        }
        if (draft.unknown) {
          this.#ui.indicator("Checking save…");
          reply = await request(activation, `outcome?operation=${fields.operation}`);
        }
      } catch (error) {
        if (draft !== this.#draft || activation !== this.#activation) return false;
        if (draft.unknown && (!error.status || error.status === 404)) {
          this.#ui.indicator("Save uncertain");
          this.#ui.toast("Save outcome unknown. Check your files and keep this draft. Save to check again.");
          await this.#refresh(true);
          return false;
        }
        draft.unknown = null;
        if (error.result?.conflict && error.result.operation === fields.operation) {
          draft.paused = true;
          this.#ui.indicator("Conflict · Save to review");
          if (error.message.startsWith("Copy failed")) this.#ui.toast(error.message);
          if (draft.edit === fields.edit) {
            draft.question = { fields, result: error.result };
            this.#ask(draft.question);
          } else {
            this.#ui.toast("File changed on disk. Save again to review your latest edits.");
          }
        } else {
          const invalid = fields.kind === "board" && error.status === 400;
          this.#ui.indicator("Not saved");
          this.#ui.toast(`${invalid ? "Invalid JSON" : "Save failed"}: ${error.message}`);
          if (error.status === 409) await this.#refresh(true);
        }
        return false;
      }
      if (draft !== this.#draft || activation !== this.#activation) return false;
      draft.unknown = null;
      const { note, bootstrap, changed_since_save: changed } = reply;
      this.#update(bootstrap);
      if ((fields.action || removing) && draft.edit === fields.edit) {
        this.#replace(note, !!note && draft.raw && fields.action !== "reload", removing);
      } else {
        if (fields.action === "reload" || fields.action === "discard") {
          // The decision did not cover typing after a lost reply.
          draft.paused = true;
          this.#ui.indicator("Not saved");
          this.#ui.toast("The original changed. Keep your newer text before leaving this draft.");
          return false;
        }
        draft.acknowledge(fields, note);
        if (fields.action === "copy" && this.#ui.title() === fields.title) this.#ui.rename(note.title);
        draft.paused = false;
        this.#ui.meta();
      }
      if (reply.archive_error) this.#ui.toast("Saved, but archive is stale: " + reply.archive_error);
      if (this.#draft?.dirty) {
        if (!this.#suspended) this.#timer = setTimeout(() => this.save(), 0);
      } else {
        this.#ui.indicator(reply.archive_error ? "Saved · archive stale" : "Saved");
        if (changed) {
          this.#recheck = true;
          setTimeout(() => this.#refresh(), 0);
        }
      }
      return !fields.action;
    }

    async #drain() {
      this.#ui.commit();
      while (this.#draft?.dirty) {
        if (!await this.save()) return false;
      }
      return !this.#suspended;
    }

    // A GET opening also changes the server's revision binding. Freeze only
    // during that hand-off, never while draining an ordinary save (ruling 19).
    async #leave(load, reading = false) {
      if (this.#transition === "write" || !this.library) return;
      const ticket = ++this.#navigation;
      try {
        if (!this.#transition && !await this.#drain()) return;
        if (ticket !== this.#navigation || this.#draft?.dirty) return;
        this.#transition = reading ? "read" : "write";
        this.#ui.lock(true);
        const next = await load();
        if (ticket !== this.#navigation) return;
        if (next?.metadata) {
          if (this.#draft) this.#draft.base = next.metadata;
          else this.#item = next.metadata;
          this.#ui.meta();
        } else if (next) {
          this.#replace(next.note, next.raw, next.preserve);
          if (next.focus) this.#ui.focusTitle();
        }
      } catch (error) {
        if (ticket !== this.#navigation) return;
        this.#ui.toast(error.message);
        this.#recheck = true;
      } finally {
        if (ticket === this.#navigation) {
          this.#transition = null;
          this.#ui.lock(false);
        }
      }
    }

    async #read(id, trash) {
      const query = new URLSearchParams({ id, trash: trash ? "1" : "0", opening: ++this.#opening });
      return request(this.#activation, "notes?" + query);
    }

    open(id, trash = false) {
      return this.#leave(async () => ({ note: await this.#read(id, trash) }), true);
    }

    toggleRaw() {
      return this.#leave(() => this.editable && { note: this.note, raw: !this.raw });
    }

    // Reviewed operations retain the snapshot that was on screen when asked.
    async command(path, method, fields, complete, question) {
      if (question) {
        const context = this.library;
        const note = this.note;
        const value = await this.#ui.ask(question);
        if (!value || context !== this.library || note !== this.note) return;
        fields = fields(value);
        if (!fields) return;
      }
      return this.#leave(async () => {
        const data = typeof fields === "function" ? fields(this.note) : fields;
        const reply = await request(this.#activation, path, method, data);
        this.#update(reply.bootstrap);
        const next = complete(reply);
        if (reply.archive_error) this.#ui.toast("Archive stale: " + reply.archive_error);
        if (next?.id) return { note: await this.#read(next.id, false), ...next };
        return next;
      });
    }

    async follow(target, create) {
      const source = this.note;
      const activation = this.#activation;
      const resolve = () => request(activation, "resolve?" + new URLSearchParams({ target }));
      const current = () => this.note === source && this.#activation === activation && !this.#suspended;
      try {
        const result = await resolve();
        if (!current()) return;
        if (result.id) return this.open(result.id);
        const answer = await this.#ui.ask({
          title: `Create “${target}”?`, desc: "This note does not exist yet. Create and open it now?",
          confirm: "Create",
        });
        if (!answer || !current()) return;
        const fresh = await resolve();
        if (!current()) return;
        if (fresh.id) return this.open(fresh.id);
        create(target, source.folder);
      } catch (error) {
        if (current()) this.#ui.toast(error.message);
      }
    }

    async upload(file) {
      const draft = this.#draft;
      const activation = this.#activation;
      const current = () => draft && this.#draft === draft && activation === this.#activation &&
        !this.#transition && !this.#suspended;
      try {
        const data_url = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = () => reject(reader.error);
          reader.readAsDataURL(file);
        });
        if (!current()) return;
        const result = await request(activation, "assets", "POST", { filename: file.name, data_url });
        if (current()) {
          this.#ui.toast("Image added");
          return result;
        }
      } catch (error) {
        if (current()) this.#ui.toast("Upload failed: " + error.message);
      }
    }

    async #activate(library) {
      const status = await request(library.activation, "status");
      if (status.activation !== library.activation) throw Error("Vault changed again. Please retry.");
      this.#ui.reset();
      this.#update(library);
      this.#replace(null);
      const first = library.notes[0];
      return { note: first ? await this.#read(first.id, false) : null };
    }

    switchVault(path) {
      if (this.#suspended) return this.#offerReturn();
      return this.#leave(async () => {
        const reply = await request(this.#activation, "settings/vault", "PUT", { vault_path: path });
        const next = await this.#activate(reply.bootstrap);
        this.#ui.toast("Vault switched");
        return next;
      });
    }

    async #offerReturn() {
      const draft = this.#draft;
      const path = this.library.vault_path;
      const answer = await this.#ui.ask({
        title: "Vault changed", desc: `Saving is paused. Return to ${path} to check this draft?`,
        confirm: "Return to vault",
      });
      if (!answer || draft !== this.#draft || !this.#suspended || this.#writing) return;
      try {
        let library = await request(this.#activation, "bootstrap");
        if (library.vault_path !== path) {
          const switched = await request(library.activation, "settings/vault", "PUT", { vault_path: path });
          library = switched.bootstrap;
        }
        const status = await request(library.activation, "status");
        if (status.activation !== library.activation || status.vault_path !== path) {
          throw Error("Could not return to the original vault. Save to try again.");
        }
        this.#update(library);
        this.#suspended = false;
        // Do not GET the file here: that would overwrite the original binding.
        // The versioned save checks the old bytes under the vault guard.
        await this.save(true);
      } catch (error) {
        this.#ui.toast(error.message);
      }
    }

    async #refresh(force = false) {
      if (this.#transition || this.#suspended || (!force && (this.#checking || this.#writing))) return;
      const previous = this.library;
      const navigation = this.#navigation;
      const current = () => previous === this.library && navigation === this.#navigation &&
        !this.#transition && (!this.#writing || force) && !this.#suspended;
      this.#checking = true;
      try {
        const status = await request(this.#activation, "status");
        if (!current()) return;
        if (!force && !this.#recheck && status.activation === this.#activation &&
            status.fingerprint === previous.fingerprint && status.archive_error === previous.archive_error) return;
        const library = await request(this.#activation, "bootstrap");
        if (!current()) return;
        if (library.activation !== this.#activation) {
          if (this.#draft && (this.#draft.dirty || this.#ui.pending())) {
            this.#suspended = true;
            clearTimeout(this.#timer);
            this.#draft.question = null;
            this.#ui.indicator("Vault changed · Save to return");
            this.#offerReturn();
          } else {
            await this.#leave(() => this.#activate(library));
          }
          return;
        }
        this.#update(library);
        const old = this.note;
        if (!old || this.#draft?.dirty || this.#writing) return;
        if (this.#ui.pending()) {
          this.#recheck = true;
          return;
        }
        const summary = (old.in_trash ? library.trash : library.notes).find(item => item.id === old.id);
        const recheck = this.#recheck;
        this.#recheck = false;
        await this.#leave(async () => {
          if (!summary) return { note: null };
          const note = await this.#read(old.id, old.in_trash);
          if (note.revision !== old.revision || note.error !== old.error || recheck) {
            return { note, raw: this.raw && !note.error, preserve: true };
          }
          return { metadata: note };
        }, true);
      } catch (error) {
        if (force && current()) this.#ui.toast(error.message);
      } finally {
        this.#checking = false;
      }
    }
  };
})();
