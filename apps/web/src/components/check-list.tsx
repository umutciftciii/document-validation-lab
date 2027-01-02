"use client";

interface CheckListProps<T extends string> {
  legend: string;
  /** Seçenekler, gösterilecekleri sırayla. */
  labels: Record<T, string>;
  chosen: T[];
  onChange: (chosen: T[]) => void;
}

export function CheckList<T extends string>({ legend, labels, chosen, onChange }: CheckListProps<T>) {
  const options = Object.keys(labels) as T[];
  return (
    <fieldset>
      <legend>{legend}</legend>
      {options.map((option) => (
        <label key={option} className="check">
          <input
            type="checkbox"
            checked={chosen.includes(option)}
            onChange={({ target }) =>
              onChange(options.filter((o) => (o === option ? target.checked : chosen.includes(o))))
            }
          />
          {labels[option]}
        </label>
      ))}
    </fieldset>
  );
}
