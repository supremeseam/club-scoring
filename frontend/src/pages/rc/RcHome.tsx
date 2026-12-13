import { useAuth } from "../../auth";
import { Anchor, Badge, Button, Card, Checkbox, Group, MultiSelect, NumberInput, Select, Stack, Text, TextInput, Title } from "@mantine/core";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, useGet, type S } from "../../api/client";
import { Query, toastError, toastOk } from "../../components/bits";
import { fmtDate } from "../../lib/time";

export default function RcHome() {
  const { user } = useAuth();
  const series = useGet<S["SeriesEditor"][]>("/manage/series");
  const [sid, setSid] = useState<string | null>(null);
  return (
    <Stack>
      <Title order={2}>Race committee</Title>
      <Query q={series}>
        {(list) => (
          <>
            <Select
              label="Series"
              placeholder="Pick a series"
              data={list.filter((s) => s.status !== "complete").map((s) => ({ value: String(s.id), label: s.kind === "single" ? `${s.name} (single race)` : `${s.name} ${s.season}` }))}
              value={sid}
              onChange={setSid}
            />
            {sid && <Races seriesId={Number(sid)} />}
            {user?.role === "rc" && <SingleRace />}
          </>
        )}
      </Query>
    </Stack>
  );
}

function Races({ seriesId }: { seriesId: number }) {
  const q = useGet<S["RaceEditor"][]>(`/manage/series/${seriesId}/races`);
  const qc = useQueryClient();
  const [newDate, setNewDate] = useState(new Date().toISOString().slice(0, 10));
  const addRace = async () => {
    try {
      const r = await api<S["RaceEditor"]>(`/manage/series/${seriesId}/races`, {
        method: "POST",
        body: { date: newDate, status: "scheduled" },
      });
      await qc.invalidateQueries({ queryKey: [`/manage/series/${seriesId}/races`] });
      toastOk(`Race ${r.number} added for ${fmtDate(r.date)}`);      // stay on the list so more races can be added
    } catch (e) {
      toastError(e);
    }
  };
  return (
    <Query q={q}>
      {(races) => (
        <Stack gap="xs">
          <Group justify="space-between">
            <Text fw={600}>Races</Text>
            <Group gap="xs" align="flex-end">
              <TextInput type="date" size="xs" aria-label="Date of the new race" value={newDate} onChange={(e) => setNewDate(e.currentTarget.value)} />
              <Button size="xs" onClick={addRace} disabled={!newDate}>Add race</Button>
            </Group>
          </Group>
          {races.map((r) => (
            <Group key={r.id} justify="space-between" p="xs" style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 6 }}>
              <Anchor component={Link} to={`/rc/races/${r.id}`}>Race {r.number} {"·"} {fmtDate(r.date)}</Anchor>
              <Badge color={r.status === "sailed" ? "blue" : r.status === "scheduled" ? "gray" : "red"}>{r.status}</Badge>
            </Group>
          ))}
        </Stack>
      )}
    </Query>
  );
}

function SingleRace() {
  const fleets = useGet<S["FleetIO"][]>("/manage/fleets");
  const qc = useQueryClient();
  const nav = useNavigate();
  const [name, setName] = useState("");
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  const [fl, setFl] = useState<string[]>([]);
  const [requirePay, setRequirePay] = useState(false);
  const [fee, setFee] = useState<number | "">(0);
  const [format, setFormat] = useState<string | null>("fleet");
  const [target, setTarget] = useState<number | "">("");
  const create = async () => {
    try {
      const r = await api<S["RaceEditor"]>("/manage/single-races", {
        method: "POST", body: { name, date, fleet_ids: fl.map(Number), require_payment: requirePay, race_fee: fee === "" ? 0 : fee,
                race_format: format ?? "fleet", pursuit_target_minutes: format === "pursuit" && target !== "" ? target : null },
      });
      await qc.invalidateQueries({ queryKey: ["/manage/series"] });
      nav(`/rc/races/${r.id}`);
    } catch (e) { toastError(e); }
  };
  return (
    <Card withBorder mt="md">
      <Stack gap="xs">
        <Text fw={600}>New single race (not part of a series)</Text>
        <Group align="flex-end">
          <TextInput label="Race name" placeholder="e.g. Around the Island" value={name} onChange={(e) => setName(e.currentTarget.value)} />
          <TextInput label="Date" type="date" value={date} onChange={(e) => setDate(e.currentTarget.value)} />
          <MultiSelect label="Fleets" value={fl} onChange={setFl} data={(fleets.data ?? []).map((f) => ({ value: String(f.id), label: f.name }))} />
          <Select label="Race format" w={190} allowDeselect={false} value={format} onChange={setFormat}
            data={[{ value: "fleet", label: "Fleet start" }, { value: "pursuit", label: "Pursuit start" }]} />
          {format === "pursuit" && <NumberInput label="Slowest boat's expected minutes" w={140} min={1} description="Only for ORCA/TCF" value={target} onChange={(v) => setTarget(v === "" ? "" : Number(v))} />}
          <Checkbox label="Require entry fee" checked={requirePay} onChange={(e) => setRequirePay(e.currentTarget.checked)} />
          {requirePay && <NumberInput label="Fee" prefix="$" w={100} decimalScale={2} min={0} value={fee} onChange={(v) => setFee(v === "" ? "" : Number(v))} />}
          <Button onClick={create} disabled={!name || !date || fl.length === 0}>Create race</Button>
        </Group>
      </Stack>
    </Card>
  );
}
