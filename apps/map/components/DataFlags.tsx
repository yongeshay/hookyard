/** Labels for rows that are not real-world numbers: demo records (is_demo) and simulated stats (is_simulated). */
export function DataFlags({ demo, simulated }: { demo?: boolean; simulated?: boolean }) {
  if (!demo && !simulated) return null;
  return (
    <span className="data-flags">
      {demo && (
        <span className="flag flag-demo" title="Sample record, flagged is_demo">
          demo
        </span>
      )}
      {simulated && (
        <span className="flag flag-sim" title="Recorded by a simulation in sandbox mode, flagged is_simulated">
          simulated
        </span>
      )}
    </span>
  );
}

/** A short tag that sits right next to a number whose meaning is not "real, spent, posted" (see PLAN rule 1). */
export function Tag({ children, title }: { children: React.ReactNode; title?: string }) {
  return (
    <span className="flag flag-sim tag-inline" title={title}>
      {children}
    </span>
  );
}
