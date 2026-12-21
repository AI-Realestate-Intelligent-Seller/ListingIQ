type ChipGroupProps = {
  label: string;
  value: string;
  /** Value, text and how many leads it covers. */
  options: ReadonlyArray<readonly [string, string, number]>;
  onChange: (value: string) => void;
};

/** One choice out of a few, shown as pills. */
export function ChipGroup({ label, value, options, onChange }: ChipGroupProps) {
  return (
    <div role="group" aria-label={label} className="leads-chip-group">
      {options.map(([option, text, count]) => (
        <button
          key={option}
          type="button"
          className={`leads-chip${value === option ? " on" : ""}`}
          aria-pressed={value === option}
          onClick={() => onChange(option)}
        >
          {text}
          <span className="leads-chip-count">{count}</span>
        </button>
      ))}
    </div>
  );
}
