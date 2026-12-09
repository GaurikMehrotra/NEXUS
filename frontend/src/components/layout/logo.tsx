export function Logo() {
  return (
    <div className="flex items-center gap-2.5">
      <svg viewBox="0 0 32 32" className="size-7" aria-hidden="true">
        <rect width="32" height="32" rx="8" className="fill-primary" />
        <path
          d="M9 23V9l14 14V9"
          fill="none"
          strokeWidth="3"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="stroke-primary-foreground"
        />
      </svg>
      <div className="flex flex-col leading-none">
        <span className="text-sm font-semibold tracking-tight">NEXUS</span>
        <span className="text-[11px] text-muted-foreground">Knowledge Intelligence</span>
      </div>
    </div>
  );
}
