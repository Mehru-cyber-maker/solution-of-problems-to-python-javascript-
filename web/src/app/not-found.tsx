import Link from "next/link";

export default function NotFound() {
  return (
    <main className="grid min-h-dvh place-items-center px-4">
      <section className="glass max-w-md p-8 text-center">
        <h1 className="font-display text-3xl font-semibold">Page not found</h1>
        <p className="mt-2 text-ink-muted">There is nothing at this address.</p>
        <Link
          href="/"
          className="mt-6 inline-block rounded-control bg-normal px-4 py-2 font-medium text-on-accent"
        >
          Back to the start
        </Link>
      </section>
    </main>
  );
}
