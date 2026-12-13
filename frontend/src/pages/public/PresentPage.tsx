import { ActionIcon, Badge, Button, Group, Stack, Text, Title } from "@mantine/core";
import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useGet, type S } from "../../api/client";
import { Query } from "../../components/bits";
import { announceOrder, buildSlides } from "../../lib/awards";
import { fmtDate } from "../../lib/time";
import "./present.css";

const KEY = "awards-fleet-order";
const loadOrder = (): number[] => {
  try { return JSON.parse(localStorage.getItem(KEY) ?? "[]"); } catch { return []; }
};

const ordinal = (n: number) => `${n}${["th", "st", "nd", "rd"][n % 100 > 10 && n % 100 < 14 ? 0 : n % 10] ?? "th"}`;

/** Full-screen awards presentation for one race. Public data only. */
export default function PresentPage() {
  const { id } = useParams();
  const q = useGet<S["RaceResults"]>(`/races/${id}/results`);
  return (
    <div className="present">
      <Query q={q}>{(r) => <Show r={r} raceId={id!} />}</Query>
    </div>
  );
}

function Show({ r, raceId }: { r: S["RaceResults"]; raceId: string }) {
  const [saved, setSaved] = useState(loadOrder);
  const [step, setStep] = useState<number | null>(null);          // null: the set-up screen
  const order = announceOrder(r.fleets.map((f) => f.fleet_id), saved);
  const slides = buildSlides(r.fleets, order);
  const last = slides.length - 1;

  const next = useCallback(() => setStep((s) => (s === null ? 0 : Math.min(s + 1, last))), [last]);
  const back = useCallback(() => setStep((s) => (s === null || s === 0 ? null : s - 1)), []);
  const fullScreen = () => {
    if (document.fullscreenElement) void document.exitFullscreen();
    else void document.documentElement.requestFullscreen?.();
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {                          // presentation clickers send PageUp / PageDown
      if (["ArrowRight", "ArrowDown", "PageDown", " ", "Enter"].includes(e.key)) { e.preventDefault(); next(); }
      else if (["ArrowLeft", "ArrowUp", "PageUp", "Backspace"].includes(e.key)) { e.preventDefault(); back(); }
      else if (e.key === "f") fullScreen();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [next, back]);

  const move = (i: number, by: number) => {
    const o = [...order];
    [o[i], o[i + by]] = [o[i + by], o[i]];
    setSaved(o);
    try { localStorage.setItem(KEY, JSON.stringify(o)); } catch { /* the order just isn't remembered */ }
  };

  const slide = step === null ? null : slides[Math.min(step, last)];
  const provisional = !r.final || r.protests_pending > 0;
  const current = slide && slide.shown > 0 ? slide.boats[slide.shown - 1] : null;

  return (
    <>
      <Group className="present-bar" justify="space-between">
        <Button component={Link} to={`/races/${raceId}`} size="compact-sm" variant="subtle" color="gray">Close</Button>
        <Group gap="xs">
          {provisional && <Badge color="yellow" size="lg">{r.protests_pending > 0 ? "Provisional: protest pending" : "Provisional"}</Badge>}
          <Button size="compact-sm" variant="subtle" color="gray" onClick={fullScreen}>Full screen (F)</Button>
        </Group>
      </Group>

      {!slide ? (
        <Stack align="center" justify="center" className="present-stage">
          <Title order={1}>{r.series_name}</Title>
          <Text size="xl">Race {r.number}, {fmtDate(r.date)}</Text>
          {slides.length === 0 ? (
            <Text>No boats have a finishing place yet.</Text>
          ) : (
            <>
              <Text c="dimmed" mt="lg">Announcing order</Text>
              {order.map((fid, i) => (
                <Group key={fid} gap="xs">
                  <Text w={220} ta="right" fw={700}>{r.fleets.find((f) => f.fleet_id === fid)?.fleet_name}</Text>
                  <ActionIcon variant="default" disabled={i === 0} aria-label="Announce earlier" onClick={() => move(i, -1)}>{"\u2191"}</ActionIcon>
                  <ActionIcon variant="default" disabled={i === order.length - 1} aria-label="Announce later" onClick={() => move(i, 1)}>{"\u2193"}</ActionIcon>
                </Group>
              ))}
              <Button size="lg" mt="md" onClick={next}>Start</Button>
              <Text size="sm" c="dimmed">Space, arrow keys or a clicker: next and back</Text>
            </>
          )}
        </Stack>
      ) : (
        <div className="present-stage present-slide" onClick={next}>
          <Title order={1} className={current ? "present-fleet" : "present-fleet present-intro"}>{slide.fleet.fleet_name}</Title>
          {current && (
            <div key={`${slide.fleet.fleet_id}-${slide.shown}`} className={`present-card place-${current.place}`}>
              <div className="present-place">{ordinal(current.place!)}</div>
              <div className="present-name">{current.boat.name}</div>
              <div className="present-detail">
                {[current.boat.sail_number, current.boat.skipper].filter(Boolean).join("  \u00b7  ")}
                {current.guest && <Badge ml="sm" color="gray">guest</Badge>}
              </div>
              <div className="present-time">{r.is_pursuit ? "Finished after" : "Corrected"} {current.corrected}</div>
            </div>
          )}
          <Stack gap={2} align="center" mt="md">
            {slide.boats.slice(0, Math.max(slide.shown - 1, 0)).reverse().map((b) => (
              <Text key={b.boat.id} size="lg" c="dimmed">{ordinal(b.place!)}  {b.boat.name}</Text>
            ))}
          </Stack>
          <Text className="present-count" size="sm" c="dimmed">{(step ?? 0) + 1} / {slides.length}</Text>
        </div>
      )}
    </>
  );
}
