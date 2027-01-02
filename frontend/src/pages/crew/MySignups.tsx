import { Badge, Button, Card, Group, Stack, Text, Title } from "@mantine/core";
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, useGet } from "../../api/client";
import { Query, toastError } from "../../components/bits";
import { CalledOff } from "./CalledOff";
import SeasonRaces from "./SeasonRaces";
import { STATUS_COLOR, type MyBoatClaim, type SignupStatus } from "../../lib/crew";

export default function MySignups() {
  const q = useGet<SignupStatus[]>("/crew/my/signups");
  const claims = useGet<MyBoatClaim[]>("/crew/my/boat-claims");
  const qc = useQueryClient();
  const withdraw = async ({ id, rev }: SignupStatus) => {
    if (!window.confirm("Withdraw this sign-up? If you were accepted, your place opens to others.")) return;
    try {
      await api(`/crew/my/signups/${id}/withdraw?rev=${rev ?? ""}`, { method: "POST" });
    } catch (e) { toastError(e); }
    await qc.invalidateQueries({ queryKey: ["/crew/my/signups"] });          // after a refusal too: the page was out of date
  };
  return (
    <Stack className="crew-page">
      <Group justify="space-between">
        <Title order={2}>My crew sign-ups</Title>
        <Button component={Link} to="/crew" variant="light">Crew board</Button>
      </Group>
      {(claims.data ?? []).map((c) => (
        <Card key={c.id} withBorder>
          <Text fw={600}>Waiting for the race committee</Text>
          <Text size="sm">You list {c.boat} on your club profile. Once the committee confirms you skipper it, you can manage its crew here.</Text>
        </Card>
      ))}
      <Query q={q}>
        {(rows) => rows.length === 0 ? <Text c="dimmed">You have not signed up for anything yet.</Text> : (
          <Stack>
            {rows.map((s) => (
              <Card key={s.id} withBorder>
                <Group justify="space-between" align="flex-start">
                  <div>
                    <Group gap="xs">
                      <Text fw={600}>{s.boat || "Any boat"}{s.race ? `, ${s.race}` : ""}</Text>
                      <Badge color={STATUS_COLOR[s.status]}>{s.status}</Badge>
                    </Group>
                    {s.status !== "withdrawn" && s.status !== "declined" && <CalledOff off={s.called_off} boat={s.boat} />}
                    {s.marked_out && <Text size="sm">The skipper has marked you out of this one. Ask them if that is a surprise.</Text>}
                    {s.skipper_contact && (
                      <Text size="sm">Skipper: {[s.skipper_contact.name, s.skipper_contact.email, s.skipper_contact.phone, s.skipper_contact.note].filter(Boolean).join(" - ")}</Text>
                    )}
                    {s.status === "accepted" && s.boat && !s.race_id && !s.event_id && <SeasonRaces signupId={s.id} rev={s.rev} boat={s.boat} />}
                  </div>
                  {s.status !== "withdrawn" && <Button size="compact-sm" style={{ flex: "none" }} color="red" variant="light" onClick={() => withdraw(s)}>Withdraw</Button>}
                </Group>
              </Card>
            ))}
          </Stack>
        )}
      </Query>
    </Stack>
  );
}
