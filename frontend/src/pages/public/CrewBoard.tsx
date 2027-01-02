import { Alert, Anchor, Badge, Button, Card, Checkbox, Group, List, Modal, MultiSelect, Select, SegmentedControl, SimpleGrid, Stack, Text, Textarea, TextInput, Title } from "@mantine/core";
import { CalledOff } from "../crew/CalledOff";
import SeasonRaces from "../crew/SeasonRaces";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError, useGet } from "../../api/client";
import { BOARD_NOTICE, SAILOR_ACK } from "../../lib/crewTerms";
import { useAuth } from "../../auth";
import { useSite } from "../../components/Brand";
import { Query, toastError, toastOk } from "../../components/bits";
import { STATUS_COLOR, type Board, type Options, type Posting, type SignupSent, type SignupStatus } from "../../lib/crew";

type Target = { posting_id?: number; boat_id?: number; race_id?: number; event_id?: number; series_id?: number; label: string; posting?: Posting; season?: boolean };

function AlertSignup() {
  const opts = useGet<Options>("/crew/options");
  const { user } = useAuth();
  const [f, setF] = useState({ name: user && user.display_name !== user.email && user.display_name !== user.username ? user.display_name : "",
    email: user?.email ?? "", website: "", frequency: "weekly", boat_ids: [] as number[] });
  const [state, setState] = useState<"idle" | "busy" | "sent">("idle");
  if (!opts.data?.alerts_enabled) return null;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setState("busy");
    try {
      await api("/auth/csrf");
      await api("/crew/alerts", { method: "POST", body: f });
      setState("sent");
    } catch (ex) {
      setState("idle");
      toastError(ex);
    }
  };
  return (
    <Card withBorder>
      <Title order={5}>Get a digest of boats that need crew</Title>
      {state === "sent" ? (
        <Alert color="green" mt="xs">Check your email and click the link to confirm. Nothing is sent until you do.</Alert>
      ) : (
        <form onSubmit={submit}>
          <Text size="sm" c="dimmed" mb="xs">One email a day or a week listing every boat that needs crew, only when something is new. Follow a boat to hear the moment it posts. One click stops it all.</Text>
          <Group align="flex-end">
            <TextInput label="Your name" maxLength={80} value={f.name} onChange={(e) => setF({ ...f, name: e.currentTarget.value })} />
            <TextInput label="Email" type="email" required maxLength={254} value={f.email} onChange={(e) => setF({ ...f, email: e.currentTarget.value })} />
            <div style={{ position: "absolute", left: "-9999px" }} aria-hidden="true">
              <input tabIndex={-1} autoComplete="off" name="website" value={f.website} onChange={(e) => setF({ ...f, website: e.currentTarget.value })} />
            </div>
            <SegmentedControl value={f.frequency} onChange={(v) => setF({ ...f, frequency: v })} data={[{ value: "daily", label: "Daily" }, { value: "weekly", label: "Weekly" }]} />
            <Button type="submit" loading={state === "busy"}>Email me</Button>
          </Group>
          <MultiSelect mt="xs" label="Boats to hear about straight away (optional)" placeholder="Pick boats you want instant emails from" searchable clearable
            data={(opts.data?.all_boats ?? []).map((b) => ({ value: String(b.id), label: b.name }))}
            value={f.boat_ids.map(String)} onChange={(v) => setF({ ...f, boat_ids: v.map(Number) })} />
        </form>
      )}
    </Card>
  );
}

/** What happens next, in words that are true for this request. */
export function sentMessage(sent: SignupSent, email: string, alertsOn: boolean): string {
  if (!alertsOn) return "The skipper or race committee will see it when they sign in.";
  if (sent.will_email) {
    return `No skipper has an opening for this yet, or we have no way to email them. ${sent.committee_told ? "We have emailed the race committee. " : ""}`
      + `Your offer is saved, and we'll email ${email} if an opening becomes available.`;
  }
  if (!sent.skipper_told) {
    return `We could not email the skipper, but they will see your request when they sign in. ${sent.committee_told ? "We have emailed the race committee. " : ""}`
      + `We'll email ${email} when a skipper answers.`;
  }
  // at most one email a week goes to a boat whose skipper has not signed in here yet
  if (sent.told_earlier) return `We already emailed this boat this week about sailors who want to crew. They will see your request when they sign in. We'll email ${email} when a skipper answers.`;
  return `We've emailed the skipper. We'll email ${email} when a skipper answers.`;
}

/** Boat, race with its date, and position: the same words before sending and on the receipt. */
function Asked({ boat, race, role }: { boat: string; race: string; role: string }) {
  return (
    <div>
      <Text><b>Boat:</b> {boat || "any boat"}</Text>
      <Text><b>Race:</b> {race || (boat ? "any race this season" : "any race")}</Text>
      {role && <Text><b>Position:</b> {role}</Text>}
    </div>
  );
}

const SEASON = "season";                                      // every race: picked, never what an empty box turns into
type Typed = { name: string; email: string; phone: string; experience: string; message: string; website: string };

/** `kept` holds what was typed while the page is open, so closing the form to look at the board again loses nothing. */
export function SignupModal({ target: first, onClose, kept }: { target: Target; onClose: () => void; kept?: React.MutableRefObject<Typed | null> }) {
  const [target, setTarget] = useState(first);               // moves on when the opening changed while the form was open
  const [changed, setChanged] = useState(false);
  const [gone, setGone] = useState(false);                   // the opening went while the form was open
  const { user } = useAuth();
  const opts = useGet<Options>("/crew/options");
  const qc = useQueryClient();
  const [boat, setBoat] = useState<string | null>(target.boat_id ? String(target.boat_id) : null);
  const seriesLocked = !!target.series_id;
  const [race, setRace] = useState<string | null>(target.race_id ? `race-${target.race_id}` : target.event_id ? `event-${target.event_id}` : target.season ? SEASON : null);
  // Signed in: start with the name and email on the account (still editable).
  const myName = user && user.display_name !== user.email && user.display_name !== user.username ? user.display_name : "";
  const [f, setF] = useState<Typed>(kept?.current ?? { name: myName, email: user?.email ?? "", phone: "", experience: "", message: "", website: "" });
  useEffect(() => { if (kept) kept.current = f; }, [kept, f]);
  const [busy, setBusy] = useState(false);
  const [ack, setAck] = useState(false);
  const [sent, setSent] = useState<SignupSent | null>(null);
  const [error, setError] = useState<{ text: string } | null>(null);      // an object, so the same error twice is noticed twice
  // The form is longer than a phone screen: bring the error, which sits by the button, into view and read it out.
  const errorBox = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!error) return;
    errorBox.current?.focus({ preventScroll: true });
    errorBox.current?.scrollIntoView({ block: "center" });
  }, [error]);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.currentTarget.value });
  const locked = !!target.posting_id;
  /** The opening is not what this form was showing. Show it as it is now and let the sailor decide; nothing is sent again by
   *  itself. If it has gone, the same form offers the boat and race to choose from. */
  const catchUp = async () => {
    await qc.invalidateQueries({ queryKey: ["/crew/board"] });
    const board = qc.getQueryState<Board>(["/crew/board"]);
    const stale = board?.status === "error" || board?.fetchStatus === "paused";            // not loaded again: do not trust the old one
    const on = stale ? undefined : board?.data?.boats.find((b) => b.postings.some((p) => p.id === target.posting_id));
    const now = on?.postings.find((p) => p.id === target.posting_id);
    setChanged(!!now);
    setGone(!now);
    setTarget(now ? { ...target, posting: now, race_id: now.race_id ?? undefined, event_id: now.event_id ?? undefined } : { label: target.label });
    setRace(now?.race_id ? `race-${now.race_id}` : now?.event_id ? `event-${now.event_id}` : null);
    return now ? " Look at what it is now, above. If that suits you, send your request again." : `${stale ? " The board could not be loaded again." : ""} Your details are still here. Choose what to ask for instead just above, or close this to see the board.`;
  };
  // A boat with no race means the whole season, which is a lot to ask for by accident: it has to be picked.
  const undecided = !locked && !seriesLocked && !!boat && !race;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (undecided || busy) return;                            // Enter in a field gets here too
    setBusy(true);
    setError(null);
    try {
      await api("/auth/csrf");
      const result = await api<SignupSent>("/crew/signups", {
        method: "POST",
        body: { ...f, posting_id: target.posting_id ?? null, posting_key: target.posting?.key ?? "", boat_id: boat ? Number(boat) : null,
          series_id: target.series_id ?? null, acknowledged: ack,
          race_id: race?.startsWith("race-") ? Number(race.slice(5)) : null, event_id: race?.startsWith("event-") ? Number(race.slice(6)) : null },
      });
      setSent(result);
      if (kept) kept.current = null;
      await qc.invalidateQueries({ queryKey: ["/crew/board"] });
      await qc.invalidateQueries({ queryKey: ["/crew/my/signups"] });
    } catch (ex) {
      const gone = locked && ex instanceof ApiError && (ex.status === 404 || ex.code === "opening_changed" || ex.code === "opening_full");
      setError({ text: (ex instanceof Error ? ex.message : "Could not send") + (gone ? await catchUp() : "") });
    } finally {
      setBusy(false);
    }
  };
  const o = opts.data;
  const raceName = race === SEASON ? "every race this season"
    : race ? [...(o?.races ?? []).map((r) => ({ key: `race-${r.id}`, label: r.label })), ...(o?.events ?? []).map((e) => ({ key: `event-${e.id}`, label: e.label }))].find((r) => r.key === race)?.label ?? "the race above"
    : "any race";
  const scope = locked ? [target.label, target.posting?.race || "any race this season", target.posting?.role || "Crew"].join(", ")
    : seriesLocked ? `${target.label}, every race in the series`
    : `${boat ? o?.crew_boats.find((b) => String(b.id) === boat)?.name ?? target.label : "any boat"}, ${raceName}`;
  const picker = !locked && !seriesLocked && (
      <SimpleGrid cols={{ base: 1, sm: 2 }}>
        <Select label="Boat" description="Leave empty to offer to crew on any boat" clearable searchable value={boat} onChange={(x) => { setBoat(x); if (!x && race === SEASON) setRace(null); }}
          data={(opts.data?.crew_boats ?? []).map((b) => ({ value: String(b.id), label: `${b.name} (${b.sail_number})` }))} />
        <Select label="Race" description={boat ? "Pick one, or every race this season. You can say no to individual races later." : "Leave empty for any race"} clearable searchable value={race} onChange={setRace}
          data={[...(boat ? [{ value: SEASON, label: "Every race this season" }] : []), { group: "Our races", items: (opts.data?.races ?? []).map((r) => ({ value: `race-${r.id}`, label: r.label })) },
                 { group: "Other clubs' events", items: (opts.data?.events ?? []).map((e) => ({ value: `event-${e.id}`, label: e.label })) }]} />
      </SimpleGrid>
  );
  return (
    <Modal opened onClose={onClose} title={`Crew sign-up: ${target.label}`} size="lg" className="crew-page" closeButtonProps={{ "aria-label": "Close" }}>
      {sent ? (
        <Stack>
          <Alert color="green" title="Request sent">
            <Asked boat={sent.boat ?? ""} race={sent.race ?? ""} role={sent.role ?? ""} />
            <Text my="xs">You are not on the crew until a skipper accepts.</Text>
            {sentMessage(sent, f.email, !!opts.data?.alerts_enabled)}{" "}
            {user ? "You can follow it under My sign-ups." : "To follow or withdraw it, sign in with that same email address and open My sign-ups."}
          </Alert>
          <Button onClick={onClose}>Done</Button>
        </Stack>
      ) : (
        <form onSubmit={submit}>
          <Stack>
            {target.posting && (
              <Card withBorder padding="sm">
                <Text fw={700}>{changed ? "This opening has changed. It is now" : "You are asking for"}</Text>
                <Asked boat={target.label} race={target.posting.race} role={target.posting.role || "Crew"} />
              </Card>
            )}
            {seriesLocked && <Text size="sm">You'll be regular crew on {target.label} for the whole series. You can say no to individual races later.</Text>}
            {!gone && picker}
            <SimpleGrid cols={{ base: 1, sm: 2 }}>
              <TextInput label="Your name" required maxLength={80} value={f.name} onChange={set("name")} />
              <TextInput label="Email" type="email" required maxLength={254} value={f.email} onChange={set("email")} />
              <TextInput label="Phone (optional)" maxLength={30} value={f.phone} onChange={set("phone")} />
              <TextInput label="Experience" description="e.g. dinghy racing, 3 seasons on spinnaker" maxLength={200} value={f.experience} onChange={set("experience")} />
            </SimpleGrid>
            <Textarea label="Message to the skipper (optional)" maxLength={500} autosize minRows={2} value={f.message} onChange={set("message")} />
            {/* honeypot: hidden from people, irresistible to form-filling bots */}
            <div style={{ position: "absolute", left: "-9999px" }} aria-hidden="true">
              <label>Website<input tabIndex={-1} autoComplete="off" value={f.website} onChange={set("website")} /></label>
            </div>
            <Text size="xs" c="dimmed">Your name, email and phone are shown only to {boat ? "that boat's skipper" : "skippers with an opening for what you offer"} and the race committee, never on the public page.</Text>
            <Checkbox required checked={ack} onChange={(e) => setAck(e.currentTarget.checked)} label={SAILOR_ACK} />
            {gone && picker}
            <Text data-scope aria-live="polite">{undecided ? "Choose a race, or every race this season, before sending." : <>You are asking for: <b>{scope}</b></>}</Text>
            {error && <Alert ref={errorBox} tabIndex={-1} color="red" title="Not sent">{error.text}</Alert>}
            <Button type="submit" loading={busy} disabled={undecided}>{changed ? "Ask for this opening instead" : "Send request"}</Button>
          </Stack>
        </form>
      )}
    </Modal>
  );
}

/** A signed-in crew account's own sign-ups (no one else sees this box). */
function MyRequests() {
  const q = useGet<SignupStatus[]>("/crew/my/signups");
  const qc = useQueryClient();
  const withdraw = async ({ id, rev }: SignupStatus) => {
    if (!window.confirm("Withdraw this sign-up? If you were accepted, your place opens to others.")) return;
    try {
      await api(`/crew/my/signups/${id}/withdraw?rev=${rev ?? ""}`, { method: "POST" });
      toastOk("Request withdrawn");
    } catch (e) { toastError(e); }
    await qc.invalidateQueries({ queryKey: ["/crew/my/signups"] });            // after a refusal too: the page was out of date
    await qc.invalidateQueries({ queryKey: ["/crew/board"] });
  };
  const rows = (q.data ?? []).filter((s) => s.status !== "withdrawn");
  if (!rows.length) return null;
  return (
    <Card withBorder>
      <Title order={4} mb="xs">Your requests</Title>
      <Stack gap="xs">
        {rows.map((s) => (
          <Group key={s.id} justify="space-between" align="flex-start">
            <div>
              <Group gap="xs">
                <Text fw={600}>{s.boat || "Any boat"}{s.race ? `, ${s.race}` : ""}</Text>
                <Badge color={STATUS_COLOR[s.status]}>{s.status}</Badge>
              </Group>
              {s.status !== "declined" && <CalledOff off={s.called_off} boat={s.boat} />}
              {s.skipper_contact && (
                <Text size="sm">Skipper: {[s.skipper_contact.name, s.skipper_contact.email, s.skipper_contact.phone, s.skipper_contact.note].filter(Boolean).join(" - ")}</Text>
              )}
              {s.status === "accepted" && s.boat && !s.race_id && !s.event_id && <SeasonRaces signupId={s.id} rev={s.rev} boat={s.boat} />}
            </div>
            <Button size="compact-sm" style={{ flex: "none" }} variant="light" color="red" onClick={() => withdraw(s)}>Withdraw</Button>
          </Group>
        ))}
      </Stack>
    </Card>
  );
}

/** "Wet Wednesday - Race 2 (Apr 14)" -> series "Wet Wednesday", what "Race 2", when "Apr 14". */
function splitLabel(label: string): { series: string; what: string; when: string } {
  const m = label.match(/^(.*?) - (.*?)(?: \(([^)]*)\))?$/);
  return m ? { series: m[1], what: m[2], when: m[3] ?? "" } : { series: label, what: "", when: "" };
}

const JOIN_BTN = { flex: "none" } as const;

function PostingRow({ p, onJoin }: { p: Posting; onJoin: () => void }) {
  const l = p.race ? splitLabel(p.race) : null;
  const title = l ? [l.what, l.when].filter(Boolean).join(" · ") || l.series : "Any race";
  return (
    <Group justify="space-between" align="center" gap="xs">
      <div style={{ minWidth: 0 }}>
        <Text size="sm" fw={500}>{title}</Text>
        <Text size="xs" c="dimmed">
          {p.role || "Crew"} · {p.spots} spot{p.spots === 1 ? "" : "s"}{p.experience ? ` · wants ${p.experience}` : ""}
          {p.interested ? ` · ${p.interested} interested` : ""}
        </Text>
        {p.notes && <Text size="xs">{p.notes}</Text>}
      </div>
      <Button size="compact-sm" style={JOIN_BTN} onClick={onJoin}>{p.race_id ? "Ask to crew this race" : "Ask to crew"}</Button>
    </Group>
  );
}

/** A boat's openings, with a series of races folded into one line that opens on tap. */
function PostingGroups({ postings, onJoin, onJoinSeries }: { postings: Posting[]; onJoin: (p: Posting) => void; onJoinSeries: (seriesId: number, series: string) => void }) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const groups: { key: string; series: string; items: Posting[] }[] = [];
  for (const p of postings) {
    const series = p.race ? splitLabel(p.race).series : "";
    const key = series || "any";
    let g = groups.find((x) => x.key === key);
    if (!g) groups.push((g = { key, series, items: [] }));
    g.items.push(p);
  }
  return (
    <Stack gap="xs">
      {groups.map((g) => {
        if (g.items.length === 1 && !(g.series && g.items[0].series_id)) return <PostingRow key={g.key} p={g.items[0]} onJoin={() => onJoin(g.items[0])} />;
        const shown = open[g.key] ?? false;
        const spots = Math.max(...g.items.map((p) => p.spots));
        return (
          <div key={g.key}>
            <Group justify="space-between" gap="xs" onClick={() => setOpen({ ...open, [g.key]: !shown })} style={{ cursor: "pointer" }}>
              <div style={{ minWidth: 0 }}>
                <Text size="sm" fw={600}>{g.series || "Any race"}</Text>
                <Text size="xs" c="dimmed">{g.items.length} race{g.items.length === 1 ? "" : "s"} · up to {spots} spot{spots === 1 ? "" : "s"}</Text>
              </div>
              <Button size="compact-sm" variant="light" style={JOIN_BTN}>{shown ? "Hide races" : "See races"}</Button>
            </Group>
            {g.items[0].series_id && (
              <Button size="compact-sm" variant="light" mt={4} onClick={() => onJoinSeries(g.items[0].series_id as number, g.series)}>Ask to crew this series</Button>
            )}
            {shown && (
              <Stack gap="xs" mt="xs" pl="sm" style={{ borderLeft: "2px solid var(--mantine-color-gray-3)" }}>
                {g.items.map((p) => <PostingRow key={p.id} p={p} onJoin={() => onJoin(p)} />)}
              </Stack>
            )}
          </div>
        );
      })}
    </Stack>
  );
}

/** Three steps for sailors, and the way in for someone with a boat. */
function HowItWorks() {
  const { user } = useAuth();
  const emails = useGet<Options>("/crew/options").data?.alerts_enabled;
  const [boat, setBoat] = useState(false);
  const cognito = useSite().data?.auth_mode === "cognito";
  return (
    <Card withBorder>
      <Title order={4} mb="xs">How to get a ride</Title>
      <List type="ordered" spacing={4} styles={{ itemWrapper: { display: "inline" } }}>
        <List.Item>Pick a boat or a race below.</List.Item>
        <List.Item>Send your request. You don't need an account.</List.Item>
        <List.Item>{emails ? "Get the skipper's answer by email." : "Sign in with the same email address to see the skipper's answer."}</List.Item>
      </List>
      <Group mt="sm">
        {user?.manages_boats
          ? <Button component={Link} to="/skipper" variant="light">Find crew for my boat</Button>
          : <Button variant="light" aria-expanded={boat} onClick={() => setBoat((o) => !o)}>Have a boat that needs crew?</Button>}
      </Group>
      {boat && !user?.manages_boats && (
        <Stack gap="xs" mt="sm">
          <Text>Anyone can crew. Finding crew for your own boat is for club members.</Text>
          <List type="ordered" spacing={4} styles={{ itemWrapper: { display: "inline" } }}>
            {cognito
              ? <List.Item>Sign in with your member account and add your boat to your profile on the club website.</List.Item>
              : <List.Item>Ask the race committee for a skipper login.</List.Item>}
            <List.Item>The race committee confirms you skipper the boat.</List.Item>
            <List.Item>Come back here and choose "Find crew for my boat".</List.Item>
          </List>
          {!user && <Group><Button component={Link} to="/login">Sign in</Button></Group>}
        </Stack>
      )}
    </Card>
  );
}

export default function CrewBoard() {
  const board = useGet<Board>("/crew/board");
  const { user } = useAuth();
  const emails = useGet<Options>("/crew/options").data?.alerts_enabled;
  const cognito = useSite().data?.auth_mode === "cognito";
  const [target, setTarget] = useState<Target | null>(null);
  const [alertsOpen, setAlertsOpen] = useState(false);
  const kept = useRef<Typed | null>(null);
  return (
    <Stack className="crew-page">
      <div>
        <Title order={2}>Crew board</Title>
        <Text>Find a boat to sail on, or find crew for your own boat.</Text>
      </div>
      <HowItWorks />
      <Group gap="xs">
          <Button onClick={() => setTarget({ label: "any boat or race" })}>Offer to crew on any boat</Button>
          {emails && <Button variant="light" onClick={() => setAlertsOpen((o) => !o)}>{alertsOpen ? "Hide email alerts" : "Email me openings"}</Button>}
          {user && <Button component={Link} to="/crew/my" variant="light">My sign-ups</Button>}
          {!user && !cognito && <Button component={Link} to="/crew/join" variant="default">Skipper or crew account</Button>}
          {!user && cognito && <Button component={Link} to="/login" variant="default">Sign in</Button>}
      </Group>
      {user && <MyRequests />}
      {alertsOpen && <AlertSignup />}
      <Text c="dimmed" size="sm">{BOARD_NOTICE}</Text>
      <Query q={board}>
        {(b) => (
          <>
            <Title order={4}>Boats looking for crew</Title>
            {b.boats.length === 0 && <Text c="dimmed">No boat has posted an opening right now. You can still offer to crew above.</Text>}
            <SimpleGrid cols={{ base: 1, md: 2 }} spacing="sm">
              {b.boats.map((boat) => (
                <Card key={boat.boat_id} withBorder>
                  <Anchor component={Link} to={`/boats/${boat.boat_id}`} fw={700} className="boat-link">{boat.name}</Anchor>
                  <Text size="xs" c="dimmed" mb={4}>{[boat.sail_number, boat.design, boat.fleet].filter(Boolean).join(" · ")}</Text>
                  {boat.notes && <Text size="sm" mb="xs" lineClamp={3}>{boat.notes}</Text>}
                  <PostingGroups postings={boat.postings}
                    onJoinSeries={(sid, name) => setTarget({ boat_id: boat.boat_id, series_id: sid, label: `${boat.name}, ${name}` })}
                    onJoin={(p) => setTarget({ posting: p, posting_id: p.id, boat_id: boat.boat_id, race_id: p.race_id ?? undefined, event_id: p.event_id ?? undefined, label: boat.name })} />
                  <Button mt="sm" size="compact-sm" variant="light" onClick={() => setTarget({ boat_id: boat.boat_id, season: true, label: boat.name })}>
                    Ask to crew all season
                  </Button>
                </Card>
              ))}
            </SimpleGrid>
            {b.open_to_any > 0 && <Text size="sm" c="dimmed">{b.open_to_any} sailor{b.open_to_any === 1 ? " is" : "s are"} open to crewing on any boat, any race.</Text>}
            <Title order={4} mt="md">Upcoming races</Title>
            <Text size="sm">Happy to sail on any boat? Offer for a race, and a skipper who needs crew can pick you.</Text>
            {b.races.length === 0 && <Text c="dimmed">No upcoming races are scheduled.</Text>}
            <SimpleGrid cols={{ base: 1, md: 2 }}>
              {b.races.map((r) => (
                <Card key={r.race_id} withBorder>
                  <Group justify="space-between">
                    <div>
                      <Text fw={600}>{r.label}</Text>
                      <Text size="sm" c="dimmed">{r.volunteers} sailor{r.volunteers === 1 ? "" : "s"} offering to crew</Text>
                    </div>
                    <Button size="compact-sm" variant="light" onClick={() => setTarget({ race_id: r.race_id, label: r.label })}>Offer to crew this race</Button>
                  </Group>
                </Card>
              ))}
            </SimpleGrid>
          </>
        )}
      </Query>
      {target && <SignupModal target={target} kept={kept} onClose={() => setTarget(null)} />}
    </Stack>
  );
}
