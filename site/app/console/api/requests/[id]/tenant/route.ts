import { guard } from "@/lib/console";
import { Refused, saveTenant } from "@/lib/store";
import { TENANT_KEYS, checkTenant } from "@/lib/validate";

/** Saves whatever tenant fields are filled; wrong values are refused with field messages, blanks are "not yet". */
export async function PUT(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const g = await guard(req);
  if (g instanceof Response) return g;
  const { id } = await params;
  const fields = Object.fromEntries(TENANT_KEYS.map((k) => [k, typeof g.body[k] === "string" ? (g.body[k] as string).trim() : ""])
    .filter(([, v]) => v !== "")) as Record<string, string>;
  const { errors } = checkTenant(fields);
  if (Object.keys(errors).length) return Response.json({ errors }, { status: 422 });
  try {
    await saveTenant(id, g.who, fields);
  } catch (e) {
    if (e instanceof Refused) return Response.json({ error: e.message }, { status: 409 });
    throw e;
  }
  return Response.json({ ok: true });
}
