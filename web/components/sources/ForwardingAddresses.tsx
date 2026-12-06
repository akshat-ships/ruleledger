"use client";

import { AtSign, Copy, MailX } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { Select, TextInput } from "@/components/ui/Fields";
import { Button, Card, ErrorNote, Pill, SectionLabel, SkeletonRows, useToast } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtDateTime } from "@/lib/format";

interface Address {
  address_id: string;
  address: string | null;
  label: string;
  allowed_domains: string[];
  audience: "workspace" | "reviewers" | "owners";
  created_by: string;
  created_at: string;
  disabled_at: string | null;
  accepted_30d: number;
  refused_30d: number;
  last_accepted_at: string | null;
}

const WHO: Record<Address["audience"], string> = { workspace: "everyone in the workspace", reviewers: "reviewers and owners", owners: "owners" };
const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

/** Owner: addresses clients CC or forward rule-change email to. Only authenticated mail from listed domains is kept. */
export function ForwardingAddresses() {
  const [data, setData] = useState<{ configured: boolean; addresses: Address[] } | null>(null);
  const [label, setLabel] = useState("");
  const [domains, setDomains] = useState("");
  const [audience, setAudience] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const toast = useToast();
  const load = useCallback(() => {
    api<{ configured: boolean; addresses: Address[] }>("/governance/inbound-addresses").then(setData, (e) => setError(message(e, "Could not load forwarding addresses.")));
  }, []);
  useEffect(load, [load]);
  const list = domains.split(/[\s,;]+/).map((d) => d.trim()).filter(Boolean);
  const create = async () => {
    setBusy("create");
    setError("");
    try {
      await api("/governance/inbound-addresses", { method: "POST", body: { label: label.trim(), allowed_domains: list, audience } });
      setLabel("");
      setDomains("");
      setAudience("");
      toast("Address created");
      load();
    } catch (e) {
      setError(message(e, "Could not create the address."));
    } finally {
      setBusy("");
    }
  };
  if (!data) return error ? <ErrorNote message={error} onRetry={load} /> : <SkeletonRows rows={1} />;
  return (
    <section className="space-y-3" aria-label="Forwarding addresses">
      <SectionLabel icon={AtSign} count={data.addresses.filter((a) => !a.disabled_at).length}>Forwarding addresses</SectionLabel>
      <p className="text-sm text-muted">Ask clients to CC or forward rule changes to an address. Only mail from the domains you list, that their mail system signed (DMARC), is kept; it is read like any email.</p>
      {!data.configured && <p className="text-sm text-muted">Forwarding addresses are not set up for this deployment yet (an administrator sets the inbound mail domain).</p>}
      {data.configured && (
        <Card className="space-y-3 p-4" aria-label="New forwarding address">
          <div className="grid gap-3 sm:grid-cols-3">
            <TextInput label="Name" value={label} onChange={setLabel} maxLength={80} required />
            <TextInput label="Sender domains allowed" value={domains} onChange={setDomains} maxLength={600} required />
            <Select label="Who can read what arrives" value={audience} onChange={setAudience} placeholder="Choose"
              options={[{ value: "workspace", label: "Everyone in the workspace" }, { value: "reviewers", label: "Reviewers and owners" }, { value: "owners", label: "Owners only" }]} />
          </div>
          <p className="text-xs text-muted">Domains separated by commas, e.g. northwind.com, kestrel.in. Subdomains are included.</p>
          {error && <ErrorNote message={error} />}
          <Button variant="primary" icon={AtSign} busy={busy === "create"} disabled={!label.trim() || !list.length || !audience || !!busy} onClick={create}>Create address</Button>
        </Card>
      )}
      {data.addresses.length > 0 && (
        <ul className="space-y-2" aria-label="Addresses">
          {data.addresses.map((a) => (
            <Card as="li" key={a.address_id} className={`space-y-1 p-4 ${a.disabled_at ? "opacity-60" : ""}`}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm font-semibold text-ink">{a.label}</p>
                {a.disabled_at ? <Pill icon={MailX}>Stopped</Pill> : <Pill>{a.accepted_30d} kept · {a.refused_30d} refused (30 days)</Pill>}
              </div>
              {a.address && <p className="break-all font-mono text-sm text-ink">{a.address}</p>}
              <p className="text-xs text-muted">From {a.allowed_domains.join(", ")} · readable by {WHO[a.audience]}
                {a.last_accepted_at ? ` · last kept ${fmtDateTime(a.last_accepted_at)}` : ""}</p>
              {!a.disabled_at && (
                <div className="flex flex-wrap gap-2 pt-1">
                  {a.address && <Button variant="outline" icon={Copy} onClick={async () => { await navigator.clipboard.writeText(a.address!).catch(() => undefined); toast("Address copied"); }}>Copy</Button>}
                  <Button variant="ghost" icon={MailX} busy={busy === a.address_id} disabled={!!busy} onClick={async () => {
                    setBusy(a.address_id);
                    try {
                      await api(`/governance/inbound-addresses/${encodeURIComponent(a.address_id)}/disable`, { method: "POST", body: {} });
                      toast("Stopped: new mail to this address is refused");
                      load();
                    } catch (e) {
                      setError(message(e, "Could not stop the address."));
                    } finally {
                      setBusy("");
                    }
                  }}>Stop accepting mail</Button>
                </div>
              )}
            </Card>
          ))}
        </ul>
      )}
    </section>
  );
}
