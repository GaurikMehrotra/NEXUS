import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MotionConfig } from "motion/react";
import type { ReactElement } from "react";

import { TooltipProvider } from "@/components/ui/tooltip";

export function renderWithProviders(ui: ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false, gcTime: 0 } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MotionConfig reducedMotion="always">
        <TooltipProvider delayDuration={0}>{ui}</TooltipProvider>
      </MotionConfig>
    </QueryClientProvider>,
  );
}
