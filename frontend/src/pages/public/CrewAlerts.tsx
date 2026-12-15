import { Alert, Button, MultiSelect, SegmentedControl, Stack, Text, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, useGet } from "../../api/client";
import type { Options } from "../../lib/crew";

type Prefs = { frequency: string; active: boolean; boat_ids: number[] };

/** The "change how often or which boats" page, opened from the link in every alert email. */
function Manage({ email, token }: { email: string; token: string }) {
  const opts = useGet<Options>("/crew/options");
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "saved" | "failed">("loading");
  useEffect(() => {
    (async () => {
      try {
        await api("/auth/csrf");
        setPrefs(await api<Prefs>("/crew/alerts/prefs", { method: "POST", body: { email, token } }));
        setState("ready");
      } catch { setState("failed"); }
    })();
  }, [email, token]);
  const save = async () => {
    if (!prefs) return;
    try {
      await api("/crew/alerts/prefs/save", { method: "POST", body: { email, token, frequency: prefs.frequency, boat_ids: prefs.boat_ids } });
      setState("saved");
    } catch { setState("failed"); }
  };
  if (state === "failed") return <Alert color="red">This link is not valid. Ask for a fresh one on the crew board.</Alert>;
  if (!prefs) return <Text>One moment...</Text>;
  return (
    <Stack>
      <Text>Settings for {email}.</Text>
      <div>
        <Text size="sm" fw={500} mb={4}>How often should we send the list of boats that need crew?</Text>
        <SegmentedControl value={prefs.frequency} onChange={(v) => setPrefs({ ...prefs, frequency: v })} data={[{ value: "daily", label: "Daily" }, { value: "weekly", label: "Weekly" }]} />
      </div>
      <MultiSelect label="Boats to hear about straight away" description="These boats are emailed the moment they post an opening, and left out of the list." searchable clearable
        data={(opts.data?.all_boats ?? []).map((b) => ({ value: String(b.id), label: b.name }))}
        value={prefs.boat_ids.map(String)} onChange={(v) => setPrefs({ ...prefs, boat_ids: v.map(Number) })} />
      <Button w="fit-content" onClick={save}>Save</Button>
      {state === "saved" && <Alert color="green">Saved.</Alert>}
    </Stack>
  );
}

/** Where the links in crew-alert emails land: confirm the address, change settings, or stop the alerts. */
export default function CrewAlerts() {
  const [params] = useSearchParams();
  const confirm = params.get("confirm");
  const manage = params.get("manage");
  const unsubscribe = params.get("unsubscribe");
  const email = confirm ?? unsubscribe ?? manage ?? "";
  const token = params.get("t") ?? "";
  const [state, setState] = useState<"idle" | "working" | "done" | "failed">("idle");

  const run = async () => {
    setState("working");
    try {
      await api("/auth/csrf");
      await api(confirm ? "/crew/alerts/confirm" : "/crew/alerts/unsubscribe", { method: "POST", body: { email, token } });
      setState("done");
    } catch {
      setState("failed");
    }
  };
  // Confirming happens when the page opens. Unsubscribing waits for a click, so a mail scanner that opens the
  // link cannot switch someone's alerts off.
  useEffect(() => {
    if (confirm) void run();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (manage) return (
    <Stack maw={520}>
      <Title order={2}>Crew alert settings</Title>
      <Manage email={manage} token={token} />
      <Button component={Link} to="/crew" variant="default" w="fit-content">Back to the crew board</Button>
    </Stack>
  );
  if (!confirm && !unsubscribe) return <Alert color="yellow">This link is not complete. Open it again from your email.</Alert>;
  return (
    <Stack maw={520}>
      <Title order={2}>{confirm ? "Crew alerts" : "Stop crew alerts"}</Title>
      {state === "working" && <Text>One moment...</Text>}
      {state === "failed" && <Alert color="red">This link is not valid or has already been used. Ask for a fresh one on the crew board.</Alert>}
      {state === "done" && confirm && <Alert color="green" title="You are on the list">We will email {email} a list of boats that need crew, and tell you straight away about any boats you follow. Every email has links to change that or stop it.</Alert>}
      {state === "done" && unsubscribe && <Alert color="green" title="Stopped">{email} will not get crew alerts any more.</Alert>}
      {unsubscribe && state === "idle" && (
        <>
          <Text>Stop crew-opening emails to {email}?</Text>
          <Button onClick={run} w="fit-content">Stop the emails</Button>
        </>
      )}
      <Button component={Link} to="/crew" variant="default" w="fit-content">Back to the crew board</Button>
    </Stack>
  );
}
