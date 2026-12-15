import { Alert, Button, Stack, Text, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../../api/client";

/** Where the links in crew-alert emails land: confirm the address, or stop the alerts. */
export default function CrewAlerts() {
  const [params] = useSearchParams();
  const confirm = params.get("confirm");
  const unsubscribe = params.get("unsubscribe");
  const email = confirm ?? unsubscribe ?? "";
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

  if (!confirm && !unsubscribe) return <Alert color="yellow">This link is not complete. Open it again from your email.</Alert>;
  return (
    <Stack maw={520}>
      <Title order={2}>{confirm ? "Crew alerts" : "Stop crew alerts"}</Title>
      {state === "working" && <Text>One moment...</Text>}
      {state === "failed" && <Alert color="red">This link is not valid or has already been used. Ask for a fresh one on the crew board.</Alert>}
      {state === "done" && confirm && <Alert color="green" title="You are on the list">We will email {email} when a boat posts that it needs crew for a race you have not already signed up for. Every email has a link to stop them.</Alert>}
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
