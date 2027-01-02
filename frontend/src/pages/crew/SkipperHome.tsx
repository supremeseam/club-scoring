import { Alert, Badge, Button, Card, Checkbox, Group, NumberInput, Select, SimpleGrid, Stack, Tabs, Text, Textarea, TextInput, Title } from "@mantine/core";
import { SKIPPER_NOTICE } from "../../lib/crewTerms";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, useGet } from "../../api/client";
import { useAuth } from "../../auth";
import { Query, toastError, toastOk } from "../../components/bits";
import { CalledOffBadge } from "./CalledOff";
import { STATUS_COLOR, type CrewInfo, type EventEntry, type Posting, type Roster, type SeriesRaces, type SignupFull, type SkipperOverview, type Told } from "../../lib/crew";

type BoatRow = SkipperOverview["boats"][number];
const EMPTY: Omit<Posting, "id" | "race"> = { race_id: null, event_id: null, role: "", spots: 1, experience: "", notes: "", is_open: true };

/** Openings, requests, races, events and the roster all follow from each other, so a change to one reloads them all. */
const refreshCrew = (qc: QueryClient, boatId: number) => Promise.all(
  ["/crew/skipper/overview", "/crew/skipper/signups", "/crew/board",
    ...["roster", "races", "events"].map((x) => `/crew/skipper/boats/${boatId}/${x}`)].map((k) => qc.invalidateQueries({ queryKey: [k] })));

const crewMembers = (n: number) => `${n} crew member${n === 1 ? "" : "s"}`;
/** Say what was saved and who heard. An email that could not go is never shown as plain "Saved". */
const toastTold = ({ notified, failed }: Told) => {
  const sent = notified ? ` ${crewMembers(notified)} emailed.` : "";
  if (failed) toastError(new Error(`Saved, but ${crewMembers(failed)} could not be emailed.${sent} You can try again at the top of this boat's page.`));
  else toastOk(sent ? `Saved.${sent}` : "Saved");
};

/** Crew who have not been told about a change because the email did not go. Trying again reaches only them. */
export function UnsentNotices({ boat }: { boat: BoatRow }) {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [off, setOff] = useState("");                         // the site cannot send email at all just now
  if (!boat.unsent) return null;
  const retry = async () => {
    setBusy(true);
    setOff("");
    try {
      const { notified, failed } = await api<Told>(`/crew/skipper/boats/${boat.id}/notices/retry`, { method: "POST" });
      if (failed) toastError(new Error(`${crewMembers(failed)} still could not be emailed. Please contact them another way.`));
      else toastOk(notified ? `${crewMembers(notified)} emailed.` : "Nobody is left to tell.");
      await refreshCrew(qc, boat.id);
    } catch (e) { if (e instanceof ApiError && e.code === "mail_off") setOff(e.message); else toastError(e); } finally { setBusy(false); }
  };
  return (
    <Alert color="red" title={`${crewMembers(boat.unsent)} not told`}>
      <Text size="sm" mb="xs">You changed which races {boat.name} is sailing, and the email to {boat.unsent === 1 ? "one of your crew" : "some of your crew"} could not be sent. Try again, or contact them yourself.</Text>
      {off && <Text size="sm" fw={600} mb="xs" role="status">{off}</Text>}
      <Button onClick={retry} loading={busy}>Try again</Button>
    </Alert>
  );
}

export function RosterView({ boat }: { boat: BoatRow }) {
  const key = `/crew/skipper/boats/${boat.id}/roster`;
  const q = useGet<Roster>(key);
  const qc = useQueryClient();
  const mark = async (signupId: number, target: string, status: "in" | "out", over = false) => {
    try {
      await api(`/crew/skipper/signups/${signupId}/targets/${target}`, { method: "POST", body: { status, boat_id: boat.id, over } });
    } catch (e) {
      if (!(e instanceof ApiError && e.code === "opening_full")) toastError(e);
      else if (window.confirm(`${e.message} Take them anyway, as one more aboard?`)) { await mark(signupId, target, status, true); return; }
    }
    await refreshCrew(qc, boat.id);                             // after a refusal too: the sailor may have left
  };
  const setSize = async (target: string, size: number | null) => {
    try {
      await api(`/crew/skipper/boats/${boat.id}/targets/${target}/size`, { method: "POST", body: { size } });
      await refreshCrew(qc, boat.id);
    } catch (e) { toastError(e); }
  };
  return (
    <Query q={q}>
      {(r) => r.crew.length === 0 && r.races.length === 0 ? (
        <Text c="dimmed" size="sm">No crew yet. Accept a request on the Requests tab and the sailor appears here.</Text>
      ) : (
        <Stack gap="md">
          <div>
            <Text fw={600} size="sm" mb={4}>Crew ({r.crew.length})</Text>
            {r.crew.length === 0 && <Text size="sm" c="dimmed">Nobody accepted yet.</Text>}
            {r.crew.map((c) => (
              <Group key={c.signup_id} gap="xs">
                <Text size="sm" fw={500}>{c.name}</Text>
                <Badge variant="light" color={c.kind === "season" ? "blue" : "gray"}>{c.kind === "season" ? "regular crew" : c.race}</Badge>
                <CalledOffBadge off={c.called_off} />
                <Text size="sm" c="dimmed" className="long-words">{[c.email, c.phone].filter(Boolean).join(" - ")}</Text>
              </Group>
            ))}
          </div>
          {r.races.map((race) => (
            <Card key={race.key} withBorder padding="sm">
              <Group justify="space-between" mb={4}>
                <Text fw={600} size="sm">{race.label}</Text>
                <Group gap="xs">
                  {race.usual_size ? (
                    <NumberInput size="xs" w={150} maw="100%" min={1} max={30} allowDecimal={false} prefix="Takes " suffix=" aboard"
                      value={race.size ?? race.usual_size} title="Windy? Take more for this race only. Open spots follow."
                      onChange={(x) => { if (x !== "") void setSize(race.key, Number(x) === race.usual_size ? null : Number(x)); }} />
                  ) : null}
                  <Badge color={race.in_count > 0 ? "green" : "gray"}>{race.in_count} sailing</Badge>
                </Group>
              </Group>
              {race.openings.map((o) => (
                <Text key={o.id} size="sm" c={o.filled >= o.spots ? "dimmed" : "orange"}>
                  Opening: {o.role || "Crew"}, {o.filled} of {o.spots} filled
                </Text>
              ))}
              {race.crew.map((x) => {
                const name = r.crew.find((c) => c.signup_id === x.signup_id)?.name ?? "";
                return (
                  <Group key={x.signup_id} justify="space-between">
                    <Text size="sm">{name}</Text>
                    <Group gap="xs">
                      <Badge color={x.status === "in" ? "green" : x.status === "waiting" ? "yellow" : "red"} variant="light">
                        {x.status === "waiting" ? "asked, no answer yet" : x.status === "out" && x.answered_by === "timeout" ? "out (no answer)" : x.status === "out" && x.answered_by === "wants" ? "out, would like to sail" : x.status}
                      </Badge>
                      <Button size="compact-xs" variant="default" onClick={() => mark(x.signup_id, race.key, x.status === "in" ? "out" : "in")}>
                        {x.status === "in" ? "Mark out" : "Mark in"}
                      </Button>
                    </Group>
                  </Group>
                );
              })}
            </Card>
          ))}
        </Stack>
      )}
    </Query>
  );
}

function RacesPicker({ boat }: { boat: BoatRow }) {
  const key = `/crew/skipper/boats/${boat.id}/races`;
  const q = useGet<SeriesRaces[]>(key);
  const qc = useQueryClient();
  const [want, setWant] = useState<Record<number, boolean>>({});
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Query q={q}>
      {(groups) => {
        const racing = (id: number, now: boolean) => want[id] ?? now;
        const all = groups.flatMap((g) => g.races);
        const turnOff = all.filter((r) => r.racing && !racing(r.id, r.racing));
        const turnOn = all.filter((r) => !r.racing && racing(r.id, r.racing));
        const save = async () => {
          setBusy(true);
          try {
            const told: Told = { notified: 0, failed: 0 };
            const send = async (ids: number[], racing: boolean) => {
              const r = await api<Told>(key, { method: "POST", body: { race_ids: ids, racing, note } });
              told.notified += r.notified; told.failed += r.failed;
            };
            if (turnOff.length) await send(turnOff.map((r) => r.id), false);
            if (turnOn.length) await send(turnOn.map((r) => r.id), true);
            setWant({}); setNote("");
            toastTold(told);
            await refreshCrew(qc, boat.id);
          } catch (e) { toastError(e); } finally { setBusy(false); }
        };
        return (
          <Stack gap="xs">
            <Text size="sm" c="dimmed">Tick the races {boat.name} is sailing: a whole series at once, or one race at a time. Un-ticking a race cancels it for your boat and emails the crew who were counting on it.</Text>
            {groups.map((g) => {
              const on = g.races.filter((r) => racing(r.id, r.racing)).length;
              return (
                <Card key={g.series_id} withBorder padding="xs">
                  <Checkbox fw={600} label={`${g.series}${g.entered ? "" : " (not entered by the committee)"}`} checked={on === g.races.length}
                    indeterminate={on > 0 && on < g.races.length}
                    onChange={(e) => setWant({ ...want, ...Object.fromEntries(g.races.map((r) => [r.id, e.currentTarget.checked])) })} />
                  <Stack gap={2} mt={4} ml="lg">
                    {g.races.map((r) => (
                      <Checkbox key={r.id} size="xs" label={r.label} checked={racing(r.id, r.racing)}
                        onChange={(e) => setWant({ ...want, [r.id]: e.currentTarget.checked })} />
                    ))}
                  </Stack>
                </Card>
              );
            })}
            {(turnOff.length > 0 || turnOn.length > 0) && (
              <Stack gap="xs">
                <Text size="sm">{turnOff.length > 0 && `Cancelling ${turnOff.length} race${turnOff.length === 1 ? "" : "s"}. `}{turnOn.length > 0 && `Adding ${turnOn.length}.`} Crew affected will be emailed.</Text>
                <TextInput label="Note to the crew (optional)" maxLength={300} value={note} onChange={(e) => setNote(e.currentTarget.value)} />
                <Group><Button loading={busy} onClick={save}>Save and notify crew</Button><Button variant="default" onClick={() => setWant({})}>Undo</Button></Group>
              </Stack>
            )}
          </Stack>
        );
      }}
    </Query>
  );
}

export function EventEntries({ boat }: { boat: BoatRow }) {
  const key = `/crew/skipper/boats/${boat.id}/events`;
  const q = useGet<EventEntry[]>(key);
  const qc = useQueryClient();
  const toggle = async (e: EventEntry) => {
    try {
      const told = await api<Told>(key + `/${e.id}`, { method: "POST", body: { entered: !e.entered } });
      if (told.notified || told.failed) toastTold(told);
      await refreshCrew(qc, boat.id);
    } catch (ex) { toastError(ex); }
  };
  return (
    <Query q={q}>
      {(events) => events.length === 0 ? <Text size="sm" c="dimmed">No other-club events are listed yet.</Text> : (
        <Stack gap={4}>
          <Text size="sm" c="dimmed">Tick the other-club races and regattas {boat.name} is entering. They then appear on your roster, and your regular crew get asked about them.</Text>
          {events.map((e) => <Checkbox key={e.id} label={e.label} checked={e.entered} onChange={() => toggle(e)} />)}
        </Stack>
      )}
    </Query>
  );
}

function InfoForm({ boat }: { boat: BoatRow }) {
  const qc = useQueryClient();
  const [v, setV] = useState<CrewInfo>(boat.info);
  const save = async () => {
    try {
      await api(`/crew/skipper/boats/${boat.id}/info`, { method: "PUT", body: v });
      toastOk("Saved");
      await refreshCrew(qc, boat.id);
    } catch (e) { toastError(e); }
  };
  const set = (k: keyof CrewInfo) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setV({ ...v, [k]: e.currentTarget.value });
  return (
    <Stack gap="xs">
      <NumberInput label="How many do you take racing, you included?" description="Set this and open spots work themselves out: this number, minus you, minus the regular crew who are in. Leave empty to post openings by hand."
        min={1} max={30} allowDecimal={false} value={v.crew_size ?? ""} onChange={(x) => setV({ ...v, crew_size: x === "" ? null : Number(x) })} />
      <Textarea label="About your crew spot" description="Shown on the public crew board. e.g. relaxed Wednesday racing, beginners welcome" maxLength={500} autosize minRows={2} value={v.notes} onChange={set("notes")} />
      <Select label="How should accepted sailors reach you?" allowDeselect={false} value={v.contact_preference}
        onChange={(x) => setV({ ...v, contact_preference: (x ?? "app") as CrewInfo["contact_preference"] })}
        data={[{ value: "app", label: "I will contact them (my details stay private)" }, { value: "email", label: "Email" }, { value: "phone", label: "Phone / text" }]} />
      <SimpleGrid cols={{ base: 1, sm: 3 }}>
        <TextInput label="Contact name" maxLength={80} value={v.contact_name} onChange={set("contact_name")} />
        <TextInput label="Contact email" maxLength={254} value={v.contact_email} onChange={set("contact_email")} />
        <TextInput label="Contact phone" maxLength={30} value={v.contact_phone} onChange={set("contact_phone")} />
      </SimpleGrid>
      <Text size="xs" c="dimmed">Contact details are shared only with sailors you accept, and only the option you choose above.</Text>
      <Group><Button onClick={save}>Save</Button></Group>
    </Stack>
  );
}

export function PostingEditor({ boat, races, events }: { boat: BoatRow; races: SkipperOverview["races"]; events: SkipperOverview["events"] }) {
  const qc = useQueryClient();
  const [v, setV] = useState<Omit<Posting, "id" | "race"> & { series_id?: number | null }>({ ...EMPTY });
  const [editing, setEditing] = useState<number | null>(null);
  const seriesList = useGet<SeriesRaces[]>(`/crew/skipper/boats/${boat.id}/races`);
  const refresh = () => refreshCrew(qc, boat.id);
  const [changed, setChanged] = useState("");                 // someone changed the opening while it was being edited here
  const changedBox = useRef<HTMLDivElement>(null);
  useEffect(() => { if (changed) changedBox.current?.focus(); }, [changed]);
  const startEdit = (p: Posting) => {
    setEditing(p.id);
    setChanged("");
    setV({ race_id: p.race_id, event_id: p.event_id ?? null, role: p.role, spots: p.spots, experience: p.experience, notes: p.notes, is_open: p.is_open ?? true, rev: p.rev });
  };
  const cancel = () => { setEditing(null); setChanged(""); setV({ ...EMPTY }); };
  const isChanged = (e: unknown) => e instanceof ApiError && e.code === "posting_changed";
  /** Keep the wording typed here, take the rest from how the opening is now, and let the skipper look before saving again. */
  const catchUp = async () => {
    await refresh();
    const now = qc.getQueryData<SkipperOverview>(["/crew/skipper/overview"])?.boats.find((b) => b.id === boat.id)?.postings.find((p) => p.id === editing);
    if (!now) { cancel(); toastError(new Error("This opening has been deleted, so nothing was saved.")); return; }
    setV((x) => ({ ...x, race_id: now.race_id, event_id: now.event_id ?? null, spots: now.spots, is_open: now.is_open, rev: now.rev }));
    setChanged(`This opening changed after you opened it. It is now ${now.is_open ? "open" : "closed"}, for ${now.race || "any race"}, with ${now.spots} spot${now.spots === 1 ? "" : "s"}${now.pulled_out ? `. ${boat.name} is not sailing it` : ""}. Your wording is kept below. Check it, then save again.`);
  };
  // the ref stops a second tap that lands before the button is redrawn as busy
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const add = async () => {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    try {
      if (editing) await api(`/crew/skipper/postings/${editing}`, { method: "PUT", body: v });
      else await api(`/crew/skipper/boats/${boat.id}/postings`, { method: "POST", body: v });
      cancel();
      await refresh();
    } catch (e) { if (isChanged(e)) await catchUp(); else toastError(e); } finally { sending.current = false; setBusy(false); }
  };
  const toggle = async (p: Posting) => {
    if (p.pulled_out && !p.is_open && !window.confirm(`You have said ${boat.name} is not sailing this. Reopening means you are after all, and your crew for it are emailed. Reopen?`)) return;
    try {
      await api(`/crew/skipper/postings/${p.id}`, { method: "PUT", body: { race_id: p.race_id, event_id: p.event_id ?? null, role: p.role, spots: p.is_open ? p.spots : Math.max(1, p.spots), experience: p.experience, notes: p.notes, is_open: !p.is_open, rev: p.rev } });
      await refresh();
    } catch (e) { toastError(e); if (isChanged(e)) await refresh(); }
  };
  const remove = async (p: Posting) => {
    if (!window.confirm(`Delete this opening: ${p.role || "Crew"}, ${p.race || "any race"}? Crew you accepted stay on your roster. Sailors still waiting for an answer are emailed that it is gone. To stop taking requests but keep it, choose Close instead.`)) return;
    try { await api(`/crew/skipper/postings/${p.id}?rev=${p.rev ?? ""}`, { method: "DELETE" }); } catch (e) { toastError(e); }
    await refresh();                                            // after a refusal too, so the next try is about what is there now
  };
  return (
    <Stack gap="sm">
      {boat.postings.map((p) => (
        <Group key={p.id} justify="space-between">
          <div>
            <Group gap="xs">
              <Text fw={600} size="sm">{p.role || "Crew"}: {p.filled ?? 0} of {p.spots} filled</Text>
              <Badge variant="light">{p.race || "Any race"}</Badge>
              <Badge color={p.is_open ? "green" : "gray"}>{p.is_open ? "open" : "closed"}</Badge>
              <CalledOffBadge off={p.pulled_out ? "boat" : ""} />
            </Group>
            {(p.experience || p.notes) && <Text size="sm" c="dimmed">{[p.experience, p.notes].filter(Boolean).join(" - ")}</Text>}
          </div>
          <Group gap="xs">
            <Button size="compact-sm" variant="default" onClick={() => startEdit(p)}>Edit</Button>
            <Button size="compact-sm" variant="light" onClick={() => toggle(p)}>{p.is_open ? "Close" : "Reopen"}</Button>
            <Button size="compact-sm" variant="subtle" color="red" onClick={() => remove(p)}>Delete</Button>
          </Group>
        </Group>
      ))}
      <Card withBorder>
        <Text fw={600} mb="xs">{editing ? "Edit opening" : "Add an opening"}</Text>
        {changed && <Alert ref={changedBox} tabIndex={-1} color="red" title="Not saved yet" mb="xs">{changed}</Alert>}
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <Select label="For" clearable searchable placeholder="Any race this season"
            value={v.series_id ? `series-${v.series_id}` : v.race_id ? `race-${v.race_id}` : v.event_id ? `event-${v.event_id}` : null}
            onChange={(x) => setV({ ...v, series_id: x?.startsWith("series-") ? Number(x.slice(7)) : null, race_id: x?.startsWith("race-") ? Number(x.slice(5)) : null, event_id: x?.startsWith("event-") ? Number(x.slice(6)) : null })}
            data={[...(editing ? [] : [{ group: "A whole series (one opening per race)", items: (seriesList.data ?? []).map((g) => ({ value: `series-${g.series_id}`, label: `Every race in ${g.series}` })) }]),
                   { group: "Our races", items: races.map((r) => ({ value: `race-${r.id}`, label: r.label })) },
                   { group: "Other clubs' events", items: events.map((e) => ({ value: `event-${e.id}`, label: e.label })) }]} />
          <TextInput label="Position" placeholder="Trimmer, bow, tactician..." maxLength={60} value={v.role} onChange={(e) => setV({ ...v, role: e.currentTarget.value })} />
          <NumberInput label="Spots" min={1} max={20} value={v.spots} onChange={(x) => setV({ ...v, spots: Number(x) || 1 })} />
          <TextInput label="Experience wanted" maxLength={120} value={v.experience} onChange={(e) => setV({ ...v, experience: e.currentTarget.value })} />
        </SimpleGrid>
        <Textarea mt="xs" label="Notes" maxLength={500} autosize minRows={1} value={v.notes} onChange={(e) => setV({ ...v, notes: e.currentTarget.value })} />
        <Group mt="sm">
          <Button onClick={add} loading={busy}>{editing ? "Save changes" : "Post opening"}</Button>
          {editing && <Button variant="default" onClick={cancel}>Cancel</Button>}
        </Group>
      </Card>
    </Stack>
  );
}

export function Requests({ onSeen, boats }: { onSeen: () => void; boats: { id: number; name: string }[] }) {
  const q = useGet<SignupFull[]>("/crew/skipper/signups");
  const qc = useQueryClient();
  const [openOnly, setOpenOnly] = useState(true);
  const respond = async ({ id, rev }: SignupFull, status: string, boat_id?: number, over = false) => {
    try {
      await api(`/crew/skipper/signups/${id}/respond`, { method: "POST", body: { status, boat_id, over, rev } });
      await qc.invalidateQueries({ queryKey: ["/crew/skipper/signups"] });
      for (const b of boats) void qc.invalidateQueries({ queryKey: [`/crew/skipper/boats/${b.id}/roster`] });
      onSeen();
      toastOk(status === "accepted" ? "Accepted. They are on your roster." : "Declined");
    } catch (e) {
      if (e instanceof ApiError && e.code === "opening_full") {
        if (window.confirm(`${e.message} Take them anyway, as one more aboard?`)) await respond({ id, rev } as SignupFull, status, boat_id, true);
        return;
      }
      toastError(e);
      await qc.invalidateQueries({ queryKey: ["/crew/skipper/signups"] });     // what was shown may be out of date
    }
  };
  const markSeen = async () => {
    try { await api("/crew/skipper/signups/mark-seen", { method: "POST" }); await qc.invalidateQueries({ queryKey: ["/crew/skipper/signups"] }); onSeen(); } catch (e) { toastError(e); }
  };
  return (
    <Query q={q}>
      {(rows) => {
        const shown = rows.filter((r) => !openOnly || r.status === "pending" || r.status === "accepted");
        return (
          <Stack>
            <Group justify="space-between">
              <Checkbox label="Hide declined" checked={openOnly} onChange={(e) => setOpenOnly(e.currentTarget.checked)} />
              <Button size="compact-sm" variant="subtle" onClick={markSeen}>Mark all as seen</Button>
            </Group>
            {shown.length === 0 && <Text c="dimmed">No requests yet. They appear here, with a badge in the menu, when sailors sign up for your boat.</Text>}
            {shown.map((r) => (
              <Card key={r.id} withBorder>
                <Group justify="space-between" align="flex-start">
                  <div>
                    <Group gap="xs">
                      <Text fw={700}>{r.name}</Text>
                      <Badge color={STATUS_COLOR[r.status]}>{r.status}</Badge>
                      {!r.seen && r.boat_id && <Badge color="red" variant="filled">new</Badge>}
                      <CalledOffBadge off={r.called_off} />
                    </Group>
                    <Text size="sm">{r.boat ? `For ${r.boat}` : "Will crew on any boat"}{r.race ? `, ${r.race}` : ""}{r.role ? ` (${r.role})` : ""}</Text>
                    {r.called_off === "boat" && <Text size="sm">You have said {r.boat} is not sailing this. To take crew for it, tick it again on the {r.boat} tab.</Text>}
                    <Text size="sm" c="dimmed" className="long-words">{[r.email, r.phone].filter(Boolean).join(" - ")}</Text>
                    {r.experience && <Text size="sm">Experience: {r.experience}</Text>}
                    {r.message && <Text size="sm">"{r.message}"</Text>}
                  </div>
                  {!r.boat_id && (
                    <Stack gap={4}>
                      {boats.filter((b) => r.boat_ids.includes(b.id)).map((b) => (
                        <Button key={b.id} size="compact-sm" color="green" disabled={r.status === "accepted"} onClick={() => respond(r, "accepted", b.id)}>
                          {r.boat_ids.length > 1 ? `Accept onto ${b.name}` : "Accept"}
                        </Button>
                      ))}
                    </Stack>
                  )}
                  {r.boat_id && (
                    <Group gap="xs">
                      <Button size="compact-sm" color="green" disabled={r.status === "accepted" || !!r.called_off} onClick={() => respond(r, "accepted")}>Accept</Button>
                      <Button size="compact-sm" variant="default" disabled={r.status === "declined"} onClick={() => respond(r, "declined")}>Decline</Button>
                    </Group>
                  )}
                </Group>
              </Card>
            ))}
          </Stack>
        );
      }}
    </Query>
  );
}

/** What a skipper still has to set up for a boat, first thing on the page. Gone once all three are done. */
function SetupChecklist({ boat, goTo }: { boat: BoatRow; goTo: (section: "info" | "races") => void }) {
  const races = useGet<SeriesRaces[]>(`/crew/skipper/boats/${boat.id}/races`);
  if (!races.data) return null;
  const steps = [
    { done: !!boat.info.crew_size, text: "Say how many you take racing. Open spots are then posted for you.", section: "info" as const },
    { done: races.data.some((g) => g.races.some((r) => r.racing)), text: "Tick the races you are sailing.", section: "races" as const },
    { done: !!(boat.info.contact_email || boat.info.contact_phone), text: "Add your contact details, and choose what accepted crew see.", section: "info" as const },
  ];
  if (steps.every((s) => s.done)) return null;
  return (
    <Card withBorder>
      <Title order={4}>Get {boat.name} ready for crew</Title>
      <Text size="sm" c="dimmed" mb="xs">{steps.filter((s) => s.done).length} of {steps.length} done</Text>
      <Stack gap="sm">
        {steps.map((s, i) => (
          <Group key={s.text} justify="space-between">
            <Text c={s.done ? "dimmed" : undefined}>{i + 1}. {s.text}</Text>
            {s.done ? <Badge color="green" style={{ flex: "none" }}>done</Badge>
              : <Button style={{ flex: "none" }} aria-label={`Do step ${i + 1}: ${s.text}`} onClick={() => goTo(s.section)}>Do this</Button>}
          </Group>
        ))}
      </Stack>
    </Card>
  );
}

export default function SkipperHome() {
  const q = useGet<SkipperOverview>("/crew/skipper/overview");
  const { refresh } = useAuth();
  const qc = useQueryClient();
  const onSeen = () => { void refresh(); void qc.invalidateQueries({ queryKey: ["/crew/skipper/overview"] }); };
  const [tab, setTab] = useState<string | null>("requests");
  const goTo = (boatId: number, section: string) => {
    setTab(`boat-${boatId}`);
    // after the tab has been drawn: a hidden panel cannot be scrolled to
    setTimeout(() => document.getElementById(`${section}-${boatId}`)?.scrollIntoView({ behavior: "smooth" }), 50);
  };
  return (
    <Stack className="crew-page">
      <Title order={2}>My boat's crew</Title>
      <Text c="dimmed" size="sm">You can change crew openings and contact details here. Your boat's name, rating and results are managed by the race committee.</Text>
      <Text c="dimmed" size="xs">{SKIPPER_NOTICE}</Text>
      <Query q={q}>
        {(o) => (
          <Stack>
          {o.boats.map((b) => <SetupChecklist key={b.id} boat={b} goTo={(s) => goTo(b.id, s)} />)}
          <Tabs value={tab} onChange={setTab}>
            <Tabs.List>
              <Tabs.Tab value="requests" rightSection={o.unseen ? <Badge color="red" variant="filled" size="sm">{o.unseen}</Badge> : null}>Requests</Tabs.Tab>
              {o.boats.map((b) => <Tabs.Tab key={b.id} value={`boat-${b.id}`}>{b.name}</Tabs.Tab>)}
            </Tabs.List>
            <Tabs.Panel value="requests" pt="md"><Requests onSeen={onSeen} boats={o.boats} /></Tabs.Panel>
            {o.boats.map((b) => (
              <Tabs.Panel key={b.id} value={`boat-${b.id}`} pt="md">
                <Stack>
                  <UnsentNotices boat={b} />
                  <Title order={4}>Crew roster</Title>
                  <RosterView boat={b} />
                  <Title order={4} mt="md">Openings</Title>
                  <PostingEditor boat={b} races={o.races} events={o.events} />
                  <Title order={4} mt="md" id={`races-${b.id}`} style={{ scrollMarginTop: 80 }}>Which races we are sailing</Title>
                  <RacesPicker boat={b} />
                  <Title order={4} mt="md">Other clubs' events</Title>
                  <EventEntries boat={b} />
                  <Title order={4} mt="md" id={`info-${b.id}`} style={{ scrollMarginTop: 80 }}>About and contact</Title>
                  <InfoForm boat={b} />
                </Stack>
              </Tabs.Panel>
            ))}
          </Tabs>
          </Stack>
        )}
      </Query>
    </Stack>
  );
}
