import { Suspense } from "react";

import { ReviewView } from "@/components/review/ReviewView";

export default function Page() {
  return (
    <Suspense>
      <ReviewView />
    </Suspense>
  );
}
