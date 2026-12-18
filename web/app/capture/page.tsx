import { Suspense } from "react";

import { CaptureView } from "@/components/capture/CaptureView";

export default function Page() {
  return (
    <Suspense>
      <CaptureView />
    </Suspense>
  );
}
