import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { ApiError } from "../api/client";
import type { Posting } from "../lib/crew";
import MySignups from "./crew/MySignups";
import { EventEntries, PostingEditor, Requests } from "./crew/SkipperHome";
import CrewBoard, { sentMessage, SignupModal } from "./public/CrewBoard";

const { api, answers } = vi.hoisted(() => ({ api: vi.fn(), answers: {} as Record<string, unknown> }));
vi.mock("../api/client", async (real) => ({ ...(await real<object>()), api, useGet: (path: string) => ({ data: answers[path], isLoading: false, error: null }) }));
vi.mock("../auth", () => ({ useAuth: () => ({ user: null }) }));
vi.mock("../components/Brand", () => ({ useSite: () => ({ data: { auth_mode: "password" } }) }));
vi.mock("../components/bits", () => ({
  Query: ({ q, children }: { q: { data: unknown }; children: (d: unknown) => ReactNode }) => (q.data ? children(q.data) : null),
  toastError: vi.fn(), toastOk: vi.fn(),
}));

let root: Root;
let qc: QueryClient;
const show = async (node: ReactNode) => {
  qc = new QueryClient();
  const at = document.body.appendChild(document.createElement("div"));
  root = createRoot(at);
  await act(async () => root.render(<MantineProvider env="test"><QueryClientProvider client={qc}><MemoryRouter>{node}</MemoryRouter></QueryClientProvider></MantineProvider>));
};
const button = (text: string) => [...document.querySelectorAll("button")].find((b) => b.textContent === text)!;
const type = (input: HTMLInputElement, value: string) => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
};
const signups = () => api.mock.calls.filter(([path]) => path === "/crew/signups");

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView = vi.fn();
  for (const k of Object.keys(answers)) delete answers[k];
  api.mockReset();
});
afterEach(async () => {
  await act(async () => root.unmount());
  document.body.innerHTML = "";
  vi.unstubAllGlobals();
});

describe("crew sign-up form", () => {
  it("shows an error beside the button, moves to it, and keeps what was typed", async () => {
    api.mockImplementation(async (path: string) => {
      if (path === "/crew/signups") throw new ApiError(409, "You have already signed up for this");
    });
    await show(<SignupModal target={{ label: "any boat" }} onClose={() => {}} />);
    const email = document.querySelector<HTMLInputElement>("input[type=email]")!;
    await act(async () => type(email, "casey@example.org"));
    for (let time = 1; time <= 2; time++) {                // the second try must draw attention as well
      await act(async () => { document.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
      const alert = document.querySelector<HTMLElement>("[role=alert]")!;
      expect(alert.textContent).toContain("already signed up");
      expect(alert.nextElementSibling).toBe(button("Send request"));
      expect(document.activeElement).toBe(alert);
      expect(alert.scrollIntoView).toHaveBeenCalledTimes(time);
      expect(signups()).toHaveLength(time);
    }
    expect(email.value).toBe("casey@example.org");
  });

  it("says who will hear about the request, and promises only what will happen", () => {
    const base = { id: 1, token: "t", status: "pending" };
    expect(sentMessage({ ...base, skipper_told: true }, "a@example.org", true)).toContain("We've emailed the skipper");
    const earlier = sentMessage({ ...base, skipper_told: true, told_earlier: true }, "a@example.org", true);
    expect(earlier).toContain("already emailed");            // about someone else's request, not this one
    expect(earlier).not.toContain("We've emailed the skipper.");
    const nobody = sentMessage({ ...base, will_email: true, committee_told: true }, "a@example.org", true);
    expect(nobody).toContain("emailed the race committee");
    expect(nobody).toContain("email a@example.org if an opening becomes available");
    expect(sentMessage({ ...base, will_email: true }, "a@example.org", true)).not.toContain("committee");
    expect(sentMessage({ ...base, skipper_told: false }, "a@example.org", true)).toContain("could not email the skipper");
    expect(sentMessage(base, "a@example.org", false)).not.toContain("email a@example.org");
  });
});

describe("a sign-up form that is out of date", () => {
  const posting = { id: 5, key: "k1", race_id: 1, race: "Wednesday Night - Race 1 (Jan 04)", role: "Bow", spots: 1, experience: "", notes: "" } as Posting;
  const target = { posting_id: 5, boat_id: 1, race_id: 1, label: "Alba", posting };

  it("shows what is being asked for, sends it back, and keeps the form on a conflict", async () => {
    api.mockImplementation(async (path: string) => {
      if (path === "/crew/signups") throw new ApiError(409, "Alba has changed this opening. It is now Bow for Race 2.", "opening_changed");
    });
    await show(<SignupModal target={target} onClose={() => {}} />);
    const refreshed = vi.spyOn(qc, "invalidateQueries");
    for (const part of ["Alba", "Race 1 (Jan 04)", "Bow"]) expect(document.querySelector("form")!.textContent).toContain(part);
    const email = document.querySelector<HTMLInputElement>("input[type=email]")!;
    await act(async () => type(email, "casey@example.org"));
    await act(async () => { document.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
    expect(signups()[0][1].body).toMatchObject({ posting_id: 5, posting_key: "k1", race_id: 1, event_id: null });
    expect(document.querySelector("[role=alert]")!.textContent).toContain("now Bow for Race 2");
    expect(email.value).toBe("casey@example.org");
    expect(refreshed).toHaveBeenCalledWith({ queryKey: ["/crew/board"] });
  });

  it("says on the receipt what the server saved", async () => {
    api.mockResolvedValue({ id: 1, token: "t", status: "pending", skipper_told: true, boat: "Alba", race: "Wednesday Night - Race 1 (Jan 04)", role: "Bow" });
    await show(<SignupModal target={{ label: "any boat" }} onClose={() => {}} />);
    await act(async () => { document.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); });
    for (const part of ["Alba", "Race 1 (Jan 04)", "Bow"]) expect(document.querySelector("[role=alert]")!.textContent).toContain(part);
  });
});

describe("crew board page", () => {
  it("offers email alerts only when the club sends them", async () => {
    answers["/crew/board"] = { boats: [], races: [], open_to_any: 0 };
    for (const on of [false, true]) {
      answers["/crew/options"] = { alerts_enabled: on };
      await show(<CrewBoard />);
      expect(!!button("Email me openings")).toBe(on);
      if (!on) await act(async () => root.unmount());
    }
  });
});

describe("a sailor's own page", () => {
  it("says when the boat has pulled out", async () => {
    const row = { status: "accepted", boat: "Alba", boat_id: 1, race: "Race 1", race_id: 1, role: "", message: "", created: "" };
    answers["/crew/my/signups"] = [{ ...row, id: 1, called_off: "boat" }, { ...row, id: 2, called_off: "" }];
    await show(<MySignups />);
    expect(document.body.textContent!.match(/Alba is not sailing this/g)).toHaveLength(1);
  });
});

describe("skipper screen", () => {
  const boat = { id: 1, name: "Alba", sail_number: "12", design: "", postings: [],
    info: { notes: "", contact_name: "", contact_email: "", contact_phone: "", contact_preference: "app" as const, crew_size: null } };

  it("posts an opening once however fast the button is pressed", async () => {
    let finish = () => {};
    api.mockImplementation(() => new Promise<void>((done) => { finish = done; }));
    await show(<PostingEditor boat={boat} races={[]} events={[]} />);
    await act(async () => { button("Post opening").click(); button("Post opening").click(); });
    expect(api).toHaveBeenCalledTimes(1);
    expect(button("Post opening").disabled).toBe(true);
    await act(async () => finish());
    expect(button("Post opening").disabled).toBe(false);
  });

  const bow = { id: 5, rev: "r1", race_id: null, event_id: 3, race: "Island Race", role: "Bow", spots: 1, experience: "", notes: "", is_open: true };
  const openEvents = { ...boat, postings: [bow] };

  it("does not save an edit over a change made elsewhere, and keeps the wording", async () => {
    await show(<PostingEditor boat={openEvents} races={[]} events={[]} />);
    await act(async () => button("Edit").click());
    const role = () => [...document.querySelectorAll("input")].find((i) => i.maxLength === 60)!;
    await act(async () => type(role(), "Foredeck"));
    qc.setQueryData(["/crew/skipper/overview"], { boats: [{ ...boat, postings: [{ ...bow, rev: "r2", is_open: false }] }] });
    api.mockRejectedValueOnce(new ApiError(409, "This opening changed", "posting_changed"));
    await act(async () => button("Save changes").click());
    expect(api.mock.calls[0][1].body).toMatchObject({ rev: "r1", is_open: true });
    expect(document.querySelector("[role=alert]")!.textContent).toContain("now closed");
    expect(role().value).toBe("Foredeck");
    api.mockResolvedValue({});
    await act(async () => button("Save changes").click());                  // the second try is made knowing how things are
    expect(api.mock.calls[1][1].body).toMatchObject({ rev: "r2", is_open: false, role: "Foredeck" });
  });

  it("refreshes everything that shows an event after leaving it", async () => {
    answers["/crew/skipper/boats/1/events"] = [{ id: 3, label: "Island Race", date: "2027-01-20", entered: true }];
    api.mockResolvedValue({ ok: true, notified: 1 });
    await show(<EventEntries boat={openEvents} />);
    const refreshed = vi.spyOn(qc, "invalidateQueries");
    await act(async () => document.querySelector<HTMLInputElement>("input[type=checkbox]")!.click());
    const keys = refreshed.mock.calls.map(([f]) => (f!.queryKey as string[])[0]);
    for (const k of ["overview", "signups", "boats/1/events", "boats/1/roster", "boats/1/races"]) expect(keys).toContain(`/crew/skipper/${k}`);
  });

  it("does not offer to accept crew for something the boat has left", async () => {
    answers["/crew/skipper/signups"] = [{ id: 7, status: "pending", called_off: "boat", boat: "Alba", boat_id: 1, race: "Island Race", race_id: null, event_id: 3, role: "",
      message: "", created: "", name: "Casey", email: "casey@example.org", phone: "", experience: "", seen: true, boat_ids: [] }];
    await show(<Requests onSeen={() => {}} boats={[{ id: 1, name: "Alba" }]} />);
    expect(button("Accept").disabled).toBe(true);
    expect(button("Decline").disabled).toBe(false);
    expect(document.body.textContent).toContain("not sailing this");
  });

  it("asks before taking one more than the opening holds", async () => {
    answers["/crew/skipper/signups"] = [{ id: 7, status: "pending", boat: "Alba", boat_id: 1, race: "", race_id: null, role: "", message: "",
      created: "", name: "Casey", email: "casey@example.org", phone: "", experience: "", seen: true, boat_ids: [] }];
    api.mockImplementation(async (_path: string, opts: { body: { over: boolean } }) => {
      if (!opts.body.over) throw new ApiError(409, "Alba has no spot left.", "opening_full");
    });
    const ask = vi.fn(() => false);
    vi.stubGlobal("confirm", ask);
    await show(<Requests onSeen={() => {}} boats={[{ id: 1, name: "Alba" }]} />);
    await act(async () => button("Accept").click());
    expect(ask).toHaveBeenCalledOnce();
    expect(api).toHaveBeenCalledTimes(1);
    ask.mockReturnValue(true);
    await act(async () => button("Accept").click());
    expect(api.mock.calls.at(-1)![1].body).toMatchObject({ status: "accepted", over: true });
  });
});
