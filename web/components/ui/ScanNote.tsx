import { AlertTriangle, ScanLine } from "lucide-react";

/** Below this, a passage read from a scan had a word the OCR engine was unsure of (often a blurred digit). */
export const OCR_CHECK = 80;

/** Shown with a passage that was read from a scan or photo by OCR; nothing for text the document itself contained. */
export function ScanNote({ confidence }: { confidence?: number | null }) {
  if (confidence === null || confidence === undefined) return null;
  if (confidence < OCR_CHECK)
    return (
      <p role="alert" className="mt-2 flex gap-2 rounded-lg border border-pending/40 bg-pending-tint p-3 text-sm text-ink">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-pending" aria-hidden />
        <span>Read from a scan, and some words were hard to read ({confidence}% sure). Check every number and name against the original before approving.</span>
      </p>
    );
  return (
    <p className="mt-1 flex items-center gap-1 font-mono text-[12px] text-muted">
      <ScanLine className="h-3 w-3" aria-hidden /> Read from a scan · {confidence}% sure
    </p>
  );
}
