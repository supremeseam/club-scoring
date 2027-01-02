import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { ApiError } from "../api/client";
import type { Posting } from "../lib/crew";
import { EventEntries, RosterView, UnsentNotices } from "./crew/SkipperHome";
import SeasonRaces from "./crew/SeasonRaces";
import { SignupModal } from "./public/CrewBoard";
import CrewRsvp from "./public/CrewRsvp";

const { api, answers, toastOk, toastError } = vi.hoisted(() => ({ api: vi.fn(), answers: {} as Record<string, unknown>, toastOk: vi.fn(), toastError: vi.fn() }));
vi.mock("../api/client", async (real) => ({ ...(await real<object>()), api, useGet: (path: string) => ({ data: answers[path], isLoading: false, error: null }) }));
vi.mock("../auth", () => ({ useAuth: () => ({ user: null }) }));
vi.mock("../components/Brand", () => ({ useSite: () => ({ data: { auth_mode: "password" } }) }));
vi.mock("../components/bits", () => ({
  Query: ({ q, children }: { q: { data: unknown }; children: (d: unknown) => ReactNode }) => (q.data ? children(q.data) : null), toastError, toastOk,
}));

let root: Root;
let qc: QueryClient;
const show = async (node: ReactNode, at = "/") => {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  root = createRoot(document.body.appendChild(document.createElement("div")));
  await act(async () => root.render(<MantineProvider env="test"><QueryClientProvider client={qc}><MemoryRouter initialEntries={[at]}>{node}</MemoryRouter></QueryClientProvider></MantineProvider>));
};
const button = (text: string) => [...document.querySelectorAll("button")].find((b) => b.textContent === text)!;
const click = (el: HTMLElement) => act(async () => el.click());
const submit = () => act(async () => { document.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
const choose = async (label: string, option: string) => {
  const id = [...document.querySelectorAll("label")].find((l) => l.textContent!.startsWith(label))!.htmlFor;
  await click(document.getElementById(id)!);
  await click([...document.querySelectorAll<HTMLElement>("[role=option]")].find((o) => o.textContent === option)!);
};
const sent = () => api.mock.calls.filter(([p]) => p === "/crew/signups").map(([, o]) => o.body);

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("confirm", () => true);
  Element.prototype.scrollIntoView = vi.fn();
  for (const k of Object.keys(answers)) delete answers[k];
  for (const f of [api, toastOk, toastError]) f.mockReset();
});
afterEach(async () => {
  await act(async () => root.unmount());
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("a sign-up whose opening has gone", () => {
  const posting = { id: 5, key: "k1", race_id: 1, race: "Spring - Race 1 (Jan 04)", role: "Bow", spots: 1, experience: "", notes: "" } as Posting;
  const event = { ...posting, race_id: null, event_id: 9, race: "Island Race (Jan 20)" } as Posting;
  const boardOf = (postings: Posting[]) => ({ boats: [{ boat_id: 1, name: "Alba", postings }], races: [], open_to_any: 0 });
  const refusals: [string, ApiError][] = [["closed", new ApiError(404, "That opening has closed.")],
    ["filled", new ApiError(409, "That opening has just been filled.", "opening_full")], ["missing", new ApiError(409, "Alba has changed this opening.", "opening_changed")]];
  const start = async (p: Posting, error: ApiError) => {
    answers["/crew/options"] = { crew_boats: [{ id: 1, name: "Alba", sail_number: "12" }], races: [{ id: 2, label: "Spring - Race 2 (Jan 11)" }], events: [{ id: 9, label: "Island Race (Jan 20)" }] };
    api.mockImplementation(async (path: string) => { if (path === "/crew/signups") throw error; });
    await show(<SignupModal target={{ posting_id: 5, posting: p, boat_id: 1, race_id: p.race_id ?? undefined, event_id: p.event_id ?? undefined, label: "Alba" }} onClose={() => {}} />);
  };

  for (const [what, error] of refusals) for (const p of [posting, event]) {
    it(`asks for nothing more until something else is chosen (${what}, ${p.event_id ? "event" : "race"})`, async () => {
      await start(p, error);
      qc.setQueryData(["/crew/board"], boardOf([]));
      await submit();
      expect(sent()).toHaveLength(1);
      expect(button("Send request").disabled).toBe(true);
      await submit();                                                       // Enter in a field
      expect(sent()).toHaveLength(1);
      await choose("Race", "Spring - Race 2 (Jan 11)");
      expect(document.querySelector("[data-scope]")!.textContent).toContain("Alba, Spring - Race 2 (Jan 11)");
      await submit();
      expect(sent()[1]).toMatchObject({ posting_id: null, boat_id: 1, race_id: 2, event_id: null });
    });
  }

  it("takes the whole season only when that is what was picked", async () => {
    await start(posting, refusals[0][1]);
    qc.setQueryData(["/crew/board"], boardOf([]));
    await submit();
    await choose("Race", "Every race this season");
    expect(document.querySelector("[data-scope]")!.textContent).toContain("Alba, every race this season");
    await submit();
    expect(sent()[1]).toMatchObject({ posting_id: null, boat_id: 1, race_id: null, event_id: null, series_id: null });
  });

  it("does not trust the old board when the new one cannot be loaded", async () => {
    await start(posting, refusals[0][1]);
    await qc.prefetchQuery({ queryKey: ["/crew/board"], queryFn: async () => boardOf([posting]) });
    const invalidate = qc.invalidateQueries.bind(qc);
    vi.spyOn(qc, "invalidateQueries").mockImplementation(async (f) => {
      await invalidate(f);
      await qc.fetchQuery({ queryKey: ["/crew/board"], queryFn: async () => { throw new Error("offline"); } }).catch(() => {});
    });
    await submit();
    expect(document.querySelector("form")!.textContent).not.toContain("It is now");
    expect(button("Send request").disabled).toBe(true);
    await submit();
    expect(sent()).toHaveLength(1);
  });

  it("does not turn any boat, any race into a whole season by picking a boat", async () => {
    answers["/crew/options"] = { crew_boats: [{ id: 1, name: "Alba", sail_number: "12" }], races: [], events: [] };
    api.mockResolvedValue({});
    await show(<SignupModal target={{ label: "any boat or race" }} onClose={() => {}} />);
    expect(document.querySelector("[data-scope]")!.textContent).toContain("any boat, any race");
    expect(button("Send request").disabled).toBe(false);
    await choose("Boat", "Alba (12)");
    expect(button("Send request").disabled).toBe(true);
  });
});

describe("answering for a race", () => {
  const info = { name: "Ann", boat: "Alba", label: "Race 1", date: "2027-01-08", status: "in", separate: false };
  const link = "/crew/rsvp?s=3&r=race-1&t=abc";

  it("tells a sailor who has left the boat, not that the boat is not sailing", async () => {
    const left = new ApiError(409, "You have left Alba's crew.", "signup_changed");
    api.mockImplementation(async (path: string) => { if (path === "/crew/rsvp") throw left; });
    await show(<CrewRsvp />, link);
    expect(document.body.textContent).toContain("You have left Alba's crew.");
    expect(document.body.textContent).not.toContain("not sailing");
    await act(async () => root.unmount());
    api.mockImplementation(async (path: string) => { if (path === "/crew/rsvp/answer") throw left; return info; });
    await show(<CrewRsvp />, link);
    await click(button("No, I cannot"));
    expect(document.body.textContent).toContain("You have left Alba's crew.");
  });

  it("says when a race was agreed separately, and that a No gives it up", async () => {
    api.mockResolvedValue({ ...info, separate: true });
    await show(<CrewRsvp />, link);
    expect(document.body.textContent).toContain("accepted for this race by itself");
    expect(button("No, I cannot").disabled).toBe(false);
  });

  it("sends the boat the page was showing, and reloads after a refusal", async () => {
    answers["/crew/my/signups/3/races"] = [{ key: "race-1", label: "Race 1", date: "", status: "in", separate: true }];
    api.mockRejectedValue(new ApiError(409, "changed", "signup_changed"));
    await show(<SeasonRaces signupId={3} rev="r1" boat="Alba" />);
    expect(document.body.textContent).toContain("accepted for this one by itself");
    const refreshed = vi.spyOn(qc, "invalidateQueries");
    await click(button("Can't make it"));
    expect(api.mock.calls[0][0]).toBe("/crew/my/signups/3/races/race-1?rev=r1");
    expect(refreshed).toHaveBeenCalledWith({ queryKey: ["/crew/my/signups"] });
  });
});

describe("a place that has been given away", () => {
  const full = new ApiError(409, "Alba has filled your place for Race 1.", "boat_full");

  it("says so on the reminder page, not that the race is off, and still lets them answer", async () => {
    api.mockImplementation(async (path: string) => {
      if (path === "/crew/rsvp/answer") throw full;
      return { name: "Ann", boat: "Alba", label: "Race 1", date: "2027-01-08", status: "out", separate: false };
    });
    await show(<CrewRsvp />, "/crew/rsvp?s=3&r=race-1&t=abc");
    await click(button("Yes, I can sail"));
    expect(document.body.textContent).toContain("Alba has filled your place for Race 1.");
    expect(document.body.textContent).not.toContain("not sailing");
    expect(document.body.textContent).not.toContain("You are in");
    expect(button("Yes, I can sail")).toBeTruthy();
  });

  it("asks the skipper before taking one more aboard, as Accept does", async () => {
    const boat = { id: 1, name: "Alba", sail_number: "12", design: "", postings: [],
      info: { notes: "", contact_name: "", contact_email: "", contact_phone: "", contact_preference: "app" as const, crew_size: 2 } };
    answers["/crew/skipper/boats/1/roster"] = { crew: [{ signup_id: 3, name: "Ann", email: "", phone: "", experience: "", kind: "season", race: "" }],
      races: [{ key: "race-1", kind: "race", label: "Race 1", date: "", in_count: 1, size: 2, usual_size: 2, crew: [{ signup_id: 3, status: "out", answered_by: "wants" }], openings: [] }] };
    const ask = vi.fn(() => false);
    vi.stubGlobal("confirm", ask);
    api.mockImplementation(async (_: string, o: { body: { over?: boolean } }) => { if (!o.body.over) throw new ApiError(409, "Alba has no spot left for Race 1.", "opening_full"); });
    await show(<RosterView boat={boat} />);
    expect(document.body.textContent).toContain("out, would like to sail");
    await click(button("Mark in"));
    expect(ask).toHaveBeenCalledTimes(1);
    expect(api).toHaveBeenCalledTimes(1);                                     // the skipper said no
    ask.mockReturnValue(true);
    await click(button("Mark in"));
    expect(api.mock.calls.at(-1)![1].body).toEqual({ status: "in", boat_id: 1, over: true });
  });
});

describe("cancellation emails that did not go", () => {
  const boat = { id: 1, name: "Alba", sail_number: "12", design: "", postings: [], unsent: 2,
    info: { notes: "", contact_name: "", contact_email: "", contact_phone: "", contact_preference: "app" as const, crew_size: null } };

  it("says so instead of only Saved", async () => {
    answers["/crew/skipper/boats/1/events"] = [{ id: 3, label: "Island Race", date: "", entered: true }];
    api.mockResolvedValue({ ok: true, notified: 1, failed: 2 });
    await show(<EventEntries boat={boat} />);
    await click(document.querySelector<HTMLInputElement>("input[type=checkbox]")!);
    expect(String(toastError.mock.calls[0][0].message)).toContain("2 crew members could not be emailed");
  });

  it("offers to try those again, and only while there are some", async () => {
    await show(<><UnsentNotices boat={boat} /><UnsentNotices boat={{ ...boat, id: 2, unsent: 0 }} /></>);
    expect(document.querySelectorAll("[role=alert]")).toHaveLength(1);
    api.mockResolvedValue({ notified: 2, failed: 0 });
    await click(button("Try again"));
    expect(api).toHaveBeenCalledWith("/crew/skipper/boats/1/notices/retry", { method: "POST" });
  });

  it("keeps the notice and says why when email is off", async () => {
    await show(<UnsentNotices boat={boat} />);
    api.mockRejectedValue(new ApiError(409, "Email is turned off at the moment.", "mail_off"));
    await click(button("Try again"));
    expect(document.querySelector("[role=alert]")!.textContent).toContain("Email is turned off at the moment.");
    expect(button("Try again").disabled).toBe(false);
  });
});
