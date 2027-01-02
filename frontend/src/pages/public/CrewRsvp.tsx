import { Alert, Button, Group, Stack, Text, Title } from "@mantine/core";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, ApiError } from "../../api/client";

type Info = { name: string; boat: string; label: string; date: string; status: "in" | "out" | "waiting" | "cancelled"; separate?: boolean };

const hasLeft = (e: unknown): e is ApiError => e instanceof ApiError && e.code === "signup_changed";

/** Where the "Can you sail this one?" email lands. Answering needs a click, so a mail scanner opening the link
 * cannot answer for anyone. The answer can be changed any time until the race. */
export default function CrewRsvp() {
  const [params] = useSearchParams();
  const body = { signup_id: Number(params.get("s")), target: params.get("r") ?? "", token: params.get("t") ?? "" };
  const [info, setInfo] = useState<Info | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "failed">("loading");
  const [left, setLeft] = useState("");                        // the question was from a boat they are no longer crewing for
  const [filled, setFilled] = useState("");                    // they would sail after all, but someone has taken the place
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void (async () => {
      try {
        await api("/auth/csrf");
        setInfo(await api<Info>("/crew/rsvp", { method: "POST", body }));
        setState("ready");
      } catch (e) {
        if (hasLeft(e)) setLeft(e.message);
        setState("failed");
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const answer = async (status: "in" | "out") => {
    setBusy(true);
    setFilled("");
    try {
      await api("/crew/rsvp/answer", { method: "POST", body: { ...body, status } });
      setInfo((i) => (i ? { ...i, status, separate: i.separate && status === "in" } : i));
    } catch (e) {
      if (hasLeft(e)) setLeft(e.message);
      else if (e instanceof ApiError && e.code === "boat_full") { setFilled(e.message); setInfo((i) => (i ? { ...i, status: "out" } : i)); }
      else if (e instanceof ApiError && e.status === 409) setInfo((i) => (i ? { ...i, status: "cancelled" } : i));   // the boat pulled out meanwhile
      else setState("failed");
    } finally {
      setBusy(false);
    }
  };

  if (state === "loading") return <Text>One moment...</Text>;
  if (left) {
    return (
      <Stack maw={520} className="crew-page">
        <Title order={2}>This question is out of date</Title>
        <Text>{left}</Text>
        <Text>If you are crewing for another boat now, answer from that boat's email or under My sign-ups.</Text>
        <Button component={Link} to="/crew" variant="default" w="fit-content">Crew board</Button>
      </Stack>
    );
  }
  if (state === "failed" || !info) return <Alert color="red">This link is not valid, or the race has passed. Ask the skipper if you need to change your answer.</Alert>;
  if (info.status === "cancelled") {
    return (
      <Stack maw={520} className="crew-page">
        <Title order={2}>No need to answer</Title>
        <Text>{info.name}, {info.boat} is not sailing <b>{info.label}</b>.</Text>
        <Button component={Link} to="/crew" variant="default" w="fit-content">Crew board</Button>
      </Stack>
    );
  }
  return (
    <Stack maw={520} className="crew-page">
      <Title order={2}>Can you sail?</Title>
      <Text>{info.name}, {info.boat} is racing <b>{info.label}</b>.</Text>
      {info.separate && <Text>You were also accepted for this race by itself. Answering No gives up both, so the skipper will not count on you.</Text>}
      {info.status === "in" && <Alert color="green" title="You are in">The skipper is counting on you. Changed your mind? Say so below.</Alert>}
      {filled && <Alert color="yellow" title="Your place has been filled">{filled}</Alert>}
      {info.status === "out" && !filled && <Alert color="gray" title="You are out">Your spot has been opened to other sailors. If you can sail after all, tell us below and we will take it back if nobody has filled it.</Alert>}
      {info.status === "waiting" && <Text c="dimmed">We have not heard from you yet. Please answer so the skipper knows.</Text>}
      <Group>
        <Button color="green" loading={busy} disabled={info.status === "in"} onClick={() => answer("in")}>Yes, I can sail</Button>
        <Button color="red" variant="light" loading={busy} disabled={info.status === "out"} onClick={() => answer("out")}>No, I cannot</Button>
      </Group>
      <Button component={Link} to="/crew" variant="default" w="fit-content">Crew board</Button>
    </Stack>
  );
}
