import Link from "next/link";

import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-4 px-6 text-center">
      <p className="text-sm font-medium text-primary">404</p>
      <h1 className="text-2xl font-semibold tracking-tight">This page does not exist</h1>
      <p className="max-w-md text-sm text-muted-foreground">
        It may not have been built yet. Features that are still on the roadmap are listed in the
        navigation as unavailable.
      </p>
      <Button asChild variant="outline">
        <Link href="/">Back to system status</Link>
      </Button>
    </main>
  );
}
