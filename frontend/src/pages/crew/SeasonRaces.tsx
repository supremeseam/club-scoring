import { Button, Group, Stack, Text } from "@mantine/core";
import { useQueryClient } from "@tanstack/react-query";
import { api, ApiError, useGet } from "../../api/client";
import { Query, toastError, toastOk } from "../../components/bits";

type Row = { key: string; label: string; date: string; status: string; separate?: boolean };

/** A season crew member's coming races, each with In / Can't make it. A "can't" opens the spot to others. */
export default function SeasonRaces({ signupId, rev, boat }: { signupId: number; rev?: string; boat: string }) {
  const path = `/crew/my/signups/${signupId}/races`;
  const q = useGet<Row[]>(path);
  const qc = useQueryClient();
  const answer = async (r: Row, status: "in" | "out") => {
    try {
      await api(`${path}/${r.key}?rev=${rev ?? ""}`, { method: "POST", body: { status } });
      toastOk(status === "out" ? "Marked out. Your spot is open to others." : "You're in");
      await qc.invalidateQueries({ queryKey: [path] });
      await qc.invalidateQueries({ queryKey: ["/crew/board"] });
      if (r.separate) await qc.invalidateQueries({ queryKey: ["/crew/my/signups"] });     // a no closed that request as well
    } catch (e) {
      toastError(e);
      if (!(e instanceof ApiError && e.status === 409)) return;
      await qc.invalidateQueries({ queryKey: [path] });                       // the page was out of date
      await qc.invalidateQueries({ queryKey: ["/crew/my/signups"] });
    }
  };
  const leave = async () => {
    if (!window.confirm(`Leave ${boat}'s crew? This ends your place for the season and for any series, and any request for one still waiting. A race you were accepted for by itself stays: withdraw from that separately. You will be listed as available for other boats.`)) return;
    try {
      await api(`/crew/my/signups/${signupId}/leave?rev=${rev ?? ""}`, { method: "POST" });
      toastOk("You left the crew. You're listed as available for other boats.");
    } catch (e) { toastError(e); }
    await qc.invalidateQueries({ queryKey: ["/crew/my/signups"] });            // after a refusal too: the page was out of date
    await qc.invalidateQueries({ queryKey: ["/crew/board"] });
  };
  return (
    <Query q={q}>
      {(rows) => (
        <Stack gap={6} mt="xs">
          <Text size="sm" c="dimmed">You're on the crew for {boat}. Tap "Can't make it" for any race you can't sail and the skipper is told.</Text>
          {rows.map((r) => {
            const out = r.status === "out", cancelled = r.status === "cancelled";
            return (
              <Group key={r.key} justify="space-between" gap="xs">
                <Text size="sm" td={out || cancelled ? "line-through" : undefined} c={out || cancelled ? "dimmed" : undefined}>{r.label}{r.separate && !cancelled ? " (you were also accepted for this one by itself; a no covers both)" : ""}</Text>
                {cancelled ? <Text size="sm">{boat} is not sailing this</Text> : out
                  ? <Button size="compact-sm" style={{ flex: "none" }} variant="light" onClick={() => answer(r, "in")}>I can sail it</Button>
                  : <Button size="compact-sm" style={{ flex: "none" }} variant="light" color="red" onClick={() => answer(r, "out")}>Can't make it</Button>}
              </Group>
            );
          })}
          <Group><Button size="compact-sm" variant="subtle" color="red" onClick={leave}>Leave this boat</Button></Group>
        </Stack>
      )}
    </Query>
  );
}
