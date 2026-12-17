/** Shapes returned by /api/crew/* (those endpoints return plain JSON, so the types live here). */
export type Posting = {
  id: number; race_id: number | null; event_id?: number | null; series_id?: number | null; race: string; race_date?: string | null;
  role: string; spots: number; experience: string; notes: string; interested?: number; is_open?: boolean; filled?: number;
};
export type BoardBoat = { boat_id: number; name: string; sail_number: string; design: string; fleet: string; notes: string; postings: Posting[] };
export type BoardRace = { race_id: number; label: string; date: string; volunteers: number };
export type Board = { boats: BoardBoat[]; races: BoardRace[]; open_to_any: number };
export type Options = { boats: { id: number; name: string; sail_number: string }[]; crew_boats: { id: number; name: string; sail_number: string }[]; all_boats: { id: number; name: string; sail_number: string }[]; races: { id: number; label: string }[]; events?: { id: number; label: string }[]; alerts_enabled?: boolean };
export type SignupStatus = {
  id: number; status: "pending" | "accepted" | "declined" | "withdrawn"; boat: string; boat_id: number | null;
  race: string; race_id: number | null; event_id?: number | null; role: string; message: string; created: string;
  skipper_contact?: { name?: string; email?: string; phone?: string; note?: string };
};
export type SignupFull = SignupStatus & { name: string; email: string; phone: string; experience: string; seen: boolean };
export type CrewInfo = { notes: string; contact_name: string; contact_email: string; contact_phone: string; contact_preference: "app" | "email" | "phone"; crew_size: number | null };
export type SkipperOverview = {
  boats: { id: number; name: string; sail_number: string; design: string; info: CrewInfo; postings: Posting[] }[];
  unseen: number;
  races: { id: number; label: string }[];
  events: { id: number; label: string }[];
};
export type RosterCrew = { signup_id: number; name: string; email: string; phone: string; experience: string; kind: "season" | "race"; race: string };
export type RosterRace = {
  key: string; kind: "race" | "event"; label: string; date: string; in_count: number; size: number | null; usual_size: number | null;
  crew: { signup_id: number; status: "in" | "out" | "waiting"; answered_by: string }[];
  openings: { id: number; role: string; spots: number; filled: number; auto: boolean }[];
};
export type SeriesRaces = { series_id: number; series: string; entered: boolean; races: { id: number; label: string; date: string; racing: boolean }[] };
export type EventEntry = { id: number; label: string; date: string; entered: boolean };
export type Roster = { crew: RosterCrew[]; races: RosterRace[] };
export type SkipperAccount = { user_id: number; username: string; name: string; email: string; role: string; external: boolean; active: boolean; boats: { id: number; name: string }[] };
export type SkipperRequestRow = { id: number; name: string; email: string; boat_id: number | null; boat: string; message: string; created: string };

export type BoatClaimRow = { id: number; user_id: number; name: string; email: string; boat_id: number; boat: string; sail_number: string; created: string };
export type MyBoatClaim = { id: number; boat_id: number; boat: string; sail_number: string };

export const STATUS_COLOR: Record<string, string> = { pending: "yellow", accepted: "green", declined: "gray", withdrawn: "gray" };

/** Sign-up tokens for people without an account live only in this browser. */
const KEY = "crew-signup-tokens";
export function savedTokens(): string[] {
  try { return JSON.parse(localStorage.getItem(KEY) ?? "[]"); } catch { return []; }
}
export function saveToken(token: string) {
  try { localStorage.setItem(KEY, JSON.stringify([...savedTokens(), token].slice(-20))); } catch { /* private mode */ }
}
export function forgetToken(token: string) {
  try { localStorage.setItem(KEY, JSON.stringify(savedTokens().filter((t) => t !== token))); } catch { /* private mode */ }
}
