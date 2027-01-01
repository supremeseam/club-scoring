import { MantineProvider } from "@mantine/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import { PostingEditor, Requests } from "./crew/SkipperHome";
import { sentMessage, SignupModal } from "./public/CrewBoard";

const { api, answers } = vi.hoisted(() => ({ api: vi.fn(), answers: {} as Record<string, unknown> }));
vi.mock("../api/client", async (real) => ({ ...(await real<object>()), api, useGet: (path: string) => ({ data: answers[path], isLoading: false, error: null }) }));
vi.mock("../auth", () => ({ useAuth: () => ({ user: null }) }));
vi.mock("../components/bits", () => ({
  Query: ({ q, children }: { q: { data: unknown }; children: (d: unknown) => ReactNode }) => (q.data ? children(q.data) : null),
  toastError: vi.fn(), toastOk: vi.fn(),
}));

let root: Root;
const show = async (node: ReactNode) => {
  const at = document.body.appendChild(document.createElement("div"));
  root = createRoot(at);
  await act(async () => root.render(<MantineProvider env="test"><QueryClientProvider client={new QueryClient()}>{node}</QueryClientProvider></MantineProvider>));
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
    expect(sentMessage({ ...base, skipper_told: true }, "a@example.org", true)).toContain("We've told the skipper");
    const nobody = sentMessage({ ...base, will_email: true, committee_told: true }, "a@example.org", true);
    expect(nobody).toContain("told the race committee");
    expect(nobody).toContain("email a@example.org if an opening becomes available");
    expect(sentMessage({ ...base, will_email: true }, "a@example.org", true)).not.toContain("committee");
    expect(sentMessage({ ...base, skipper_told: false }, "a@example.org", true)).toContain("could not email the skipper");
    expect(sentMessage(base, "a@example.org", false)).not.toContain("email a@example.org");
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
