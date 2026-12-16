/**
 * Main column + right rail. At lg and up the rail is a sticky, internally scrolling
 * column on the right; below lg it stacks under the main column as its own section.
 */
export function PageColumns({
  main,
  rail,
  railLabel,
}: {
  main: React.ReactNode;
  rail: React.ReactNode;
  railLabel: string;
}) {
  return (
    <div className="flex min-w-0 flex-1 flex-col lg:flex-row">
      <main className="min-w-0 flex-1 px-4 pb-16 pt-6 sm:px-6 md:px-8 md:pt-7">
        <div className="w-full max-w-[880px]">{main}</div>
      </main>
      <aside
        aria-label={railLabel}
        className="min-w-0 border-t border-hairline bg-canvas px-4 py-6 sm:px-6 lg:sticky lg:top-12 lg:h-[calc(100vh-3rem)] lg:w-[340px] lg:shrink-0 lg:overflow-y-auto lg:border-t-0 lg:pl-0 lg:pr-8 lg:pt-7 xl:w-[380px]"
      >
        {rail}
      </aside>
    </div>
  );
}
