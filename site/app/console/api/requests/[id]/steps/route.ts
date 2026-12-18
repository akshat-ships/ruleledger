import { guard } from "@/lib/console";
import { Refused, getOnboarding, setStep } from "@/lib/store";
import { STEPS, checkTenant } from "@/lib/validate";

export async function POST(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const g = await guard(req);
  if (g instanceof Response) return g;
  const { id } = await params;
  const step = STEPS.find((s) => s.key === g.body.step);
  const done = g.body.done, note = typeof g.body.note === "string" ? g.body.note.trim().slice(0, 500) : "";
  if (!step || typeof done !== "boolean") return Response.json({ error: "Unknown step." }, { status: 422 });
  if (done && "needsTenant" in step) {
    const current = await getOnboarding(id);
    if (!current || !checkTenant(current.tenant).tenant) return Response.json({ error: "Fill in every tenant detail first." }, { status: 422 });
  }
  try {
    await setStep(id, g.who, step.key, done, note);
  } catch (e) {
    if (e instanceof Refused) return Response.json({ error: e.message }, { status: 409 });
    throw e;
  }
  return Response.json({ ok: true });
}
