import { clsx } from "clsx";

export function Card({ className, children }: { className?: string; children: React.ReactNode }) {
  return (
    <section
      className={clsx(
        "rounded-xl border border-line bg-white p-6 shadow-[0_1px_2px_rgba(20,20,19,0.035)]",
        className
      )}
    >
      {children}
    </section>
  );
}

export function PageTitle({ title, description }: { title: string; description: string }) {
  return (
    <div className="mb-6 flex flex-col gap-1.5 border-b border-line pb-5">
      <div className="font-mono text-[11px] font-medium uppercase tracking-[0.14em] text-stone-500">
        MergeGuardAgent · Control Plane
      </div>
      <h1 className="text-[22px] font-semibold tracking-[-0.025em] text-ink md:text-[26px]">{title}</h1>
      <p className="max-w-3xl text-[13.5px] leading-6 text-stone-500">{description}</p>
    </div>
  );
}

export function PrimaryButton({ children, className, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      className={clsx(
        "inline-flex items-center justify-center rounded-lg bg-accent px-4 py-2 text-[13px] font-medium text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.12),0_1px_2px_rgba(0,0,0,0.08)] transition hover:bg-stone-800 active:scale-[0.99] disabled:cursor-not-allowed disabled:opacity-50",
        className
      )}
      {...props}
    >
      {children}
    </button>
  );
}

export function GhostButton({ children, className, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      className={clsx(
        "w-full rounded-lg border border-line bg-white px-3 py-2 text-left text-[13px] text-stone-700 transition hover:border-stone-300 hover:bg-panel hover:text-ink",
        className
      )}
      {...props}
    >
      {children}
    </button>
  );
}
