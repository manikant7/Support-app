import { useRef, useState } from "react";

/** A row in an editor. `uid` identifies it before the server has given it an ID. */
export type Editable<T> = T & { uid: number };

/** The state of a list whose rows can be added, changed, moved and removed before saving.
 * At first, every `uid` is the position of its row. */
export function useRows<T extends object>(initial: T[]) {
  const [rows, setRows] = useState<Editable<T>[]>(() =>
    initial.map((row, index) => ({ ...row, uid: index })),
  );
  const nextUid = useRef(initial.length);
  return {
    rows,
    add: (row: T) => {
      const uid = nextUid.current++;
      setRows((current) => [...current, { ...row, uid }]);
    },
    change: (uid: number, values: Partial<T>) =>
      setRows((current) => current.map((row) => (row.uid === uid ? { ...row, ...values } : row))),
    remove: (uid: number) => setRows((current) => current.filter((row) => row.uid !== uid)),
    move: (uid: number, by: 1 | -1) =>
      setRows((current) => {
        const from = current.findIndex((row) => row.uid === uid);
        const to = from + by;
        const moved = [...current];
        const [row] = moved.splice(from, 1);
        if (!row || to < 0 || to >= current.length) return current;
        moved.splice(to, 0, row);
        return moved;
      }),
  };
}

export type Rows<T extends object> = ReturnType<typeof useRows<T>>;
