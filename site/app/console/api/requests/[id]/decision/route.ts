import { guard } from "@/lib/console";
import { Refused, decide } from "@/lib/store";

export async function POST(req: Request, { params }: { params: Promise<{ id: string }> }) {
  const g = await guard(req);
  if (g instanceof Response) return g;
  const { id } = await params;
  const approve = g.body.approve, note = typeof g.body.note === "string" ? g.body.note.trim() : "";
  if (typeof approve !== "boolean") return Response.json({ error: "Approve or decline." }, { status: 422 });
  if (note.length > 2000) return Response.json({ error: "Keep the note under 2,000 characters." }, { status: 422 });
  if (!approve && !note) return Response.json({ error: "Say why, for the record. They won't see this note." }, { status: 422 });
  try {
    await decide(id, g.who, approve, note);
  } catch (e) {
    if (e instanceof Refused) return Response.json({ error: e.message }, { status: 409 });
    throw e;
  }
  return Response.json({ ok: true });
}
