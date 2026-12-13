import { Alert, Anchor, Button, Group, Stack, Text, Title } from "@mantine/core";
import { Link, useParams } from "react-router-dom";
import { useGet, type S } from "../../api/client";
import { Query } from "../../components/bits";
import { Podium } from "../../components/Podium";
import { ResultsTable, StatusBadge } from "../../components/tables";
import { withBase } from "../../lib/base";
import { fmtDate } from "../../lib/time";

export default function RacePage() {
  const { id } = useParams();
  const e = useGet<S["RaceEntrants"]>(`/races/${id}/entrants`);
  return (
    <Query q={e}>
      {(ent) => (
        <Stack>
          {ent.status === "scheduled" ? <Entrants ent={ent} /> : <RaceResults id={id} />}
          {ent.status !== "scheduled" && ent.entered > 0 && <Entrants ent={ent} compact />}
        </Stack>
      )}
    </Query>
  );
}

/** Who has entered, per fleet. For a race not yet sailed this is the whole page. */
function Entrants({ ent, compact = false }: { ent: S["RaceEntrants"]; compact?: boolean }) {
  const single = ent.kind === "single";
  return (
    <Stack gap="xs">
      {!compact && (
        <div>
          <Title order={1}>{single ? ent.series_name : `Race ${ent.number}`}</Title>
          {!single && <Anchor component={Link} to={`/series/${ent.series_id}`}>{ent.series_name}</Anchor>}
          <Text size="sm">{fmtDate(ent.date)}</Text>
        </div>
      )}
      <Title order={compact ? 3 : 2} className="section-title">Entered ({ent.entered})</Title>
      {ent.entered === 0 && <Text c="dimmed">No boats have entered yet.</Text>}
      {ent.fleets.map((f) => (
        <Stack key={f.fleet_id} gap={2}>
          <Text fw={700}>{f.fleet_name}</Text>
          {f.boats.map((b) => (
            <Text key={b.id} size="sm">
              <b>{b.name}</b>{b.sail_number ? ` (${b.sail_number})` : ""}{b.design ? `, ${b.design}` : ""}{b.skipper ? ` \u00b7 ${b.skipper}` : ""}
            </Text>
          ))}
        </Stack>
      ))}
      {!compact && <Text size="xs" c="dimmed">Results will be posted here after the race.</Text>}
    </Stack>
  );
}

function RaceResults({ id }: { id: string | undefined }) {
  const q = useGet<S["RaceResults"]>(`/races/${id}/results`);
  return (
    <Query q={q}>
      {(r) => (
        <Stack>
          <Group justify="space-between">
            <div>
              <Title order={1}>Race {r.number}</Title>
              <Anchor component={Link} to={`/series/${r.series_id}`}>{r.series_name}</Anchor>
              <Text size="sm">{fmtDate(r.date)}</Text>
            </div>
            <Stack gap={4} align="flex-end">
              {r.status === "abandoned" ? <Text c="red" fw={600}>Abandoned</Text> : <StatusBadge final={r.final} />}
              <Group>
                {r.status === "sailed" && (
                  <Button component={Link} to={`/present/${id}`} variant="light" size="xs">
                    Present awards
                  </Button>
                )}
                <Button component="a" href={withBase(`/api/races/${id}/podium.pdf`)} variant="filled" size="xs">
                  Print podium sheet
                </Button>
                <Button component="a" href={withBase(`/api/races/${id}/results.csv`)} variant="default" size="xs">
                  CSV
                </Button>
              </Group>
            </Stack>
          </Group>
          {r.protests_pending > 0 && (
            <Alert color="yellow" title="Protest pending">
              {r.protests_pending === 1 ? "A protest is" : `${r.protests_pending} protests are`} pending for this race. Results may change.
            </Alert>
          )}
          {r.fleets.map((b) => (
            <Stack key={b.fleet_id} gap="xs">
              <Title order={3} className="section-title">
                {b.fleet_name}
                <Text span size="sm" c="dimmed"> {b.course ?? ""}{b.distance_nm ? `, ${Number(b.distance_nm).toFixed(2)} nm` : ""}</Text>
              </Title>
              <Podium block={b} />
              <ResultsTable block={b} pursuit={r.is_pursuit} />
              {b.rows.some((x) => x.note) && (
                <Stack gap={2}>
                  <Text size="xs" fw={700} tt="uppercase" c="dimmed" style={{ letterSpacing: "0.06em" }}>Penalties &amp; notes</Text>
                  {b.rows.filter((x) => x.note).map((x) => (
                    <Text key={x.boat.id} size="sm"><b>{x.boat.name}</b> ({x.code ?? x.status}): {x.note}</Text>
                  ))}
                </Stack>
              )}
            </Stack>
          ))}
          <Text size="xs" c="dimmed">
            {"†"} fallback rating used (another rating type, or the boat's first rating dated after this race) {"‡"} rating entered manually by race committee.
            {r.final ? "" : " Results are provisional and subject to protest."}
          </Text>
        </Stack>
      )}
    </Query>
  );
}
