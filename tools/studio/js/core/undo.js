// One undo stack per document across workspaces (UX-SPEC §3). An entry holds the document
// before and after; undo/redo swap whole immutable documents. Machine motion and controller
// state are never here (they go to the session log).

export function createUndo({ get, put, limit = 200 }) {
  let past = [], future = [];
  const listeners = new Set();
  const emit = () => listeners.forEach(fn => fn());
  return {
    /** apply a change: fn(doc) -> new doc (must not mutate). merge: a key; consecutive changes
     *  with the same key (one drag) fold into one undo entry. */
    apply(label, fn, { merge = null } = {}) {
      const before = get();
      const after = fn(before);
      if (after === before) return before;
      const last = past[past.length - 1];
      if (merge && last && last.merge === merge) past = [...past.slice(0, -1), { ...last, after }];
      else past = [...past.slice(-(limit - 1)), { label, before, after, merge }];
      future = [];
      put(after);
      emit();
      return after;
    },
    undo() {
      const e = past[past.length - 1];
      if (!e) return null;
      past = past.slice(0, -1);
      future = [...future, e];
      put(e.before);
      emit();
      return e.label;
    },
    redo() {
      const e = future[future.length - 1];
      if (!e) return null;
      future = future.slice(0, -1);
      past = [...past, e];
      put(e.after);
      emit();
      return e.label;
    },
    canUndo: () => past.length > 0,
    canRedo: () => future.length > 0,
    undoLabel: () => (past.length ? past[past.length - 1].label : ''),
    redoLabel: () => (future.length ? future[future.length - 1].label : ''),
    history: () => past.map(e => e.label),
    reset() { past = []; future = []; emit(); },
    onChange(fn) { listeners.add(fn); },
  };
}
