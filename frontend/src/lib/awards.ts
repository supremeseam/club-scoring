/** The order of an awards announcement: each fleet in turn, its boats from last place up to first. */

export type Placed = { place: number | null };
export type AwardFleet<R extends Placed> = { fleet_id: number; fleet_name: string; rows: R[] };

/** One screen: a fleet's title card (shown = 0), then one more boat revealed at each step. */
export type Slide<R extends Placed> = { fleet: AwardFleet<R>; boats: R[]; shown: number };

/** Fleet ids in announcing order: the saved order first, then anything new. With nothing saved, the reverse of the
 *  results order, so the club's headline fleet is announced last. */
export function announceOrder(fleetIds: number[], saved: number[] = []): number[] {
  const kept = saved.filter((id) => fleetIds.includes(id));
  return [...kept, ...[...fleetIds].reverse().filter((id) => !kept.includes(id))];
}

/** Boats with a place only (no DNC, DNF, DSQ...), last place first. */
export function buildSlides<R extends Placed>(fleets: AwardFleet<R>[], order: number[]): Slide<R>[] {
  return order.flatMap((id) => {
    const fleet = fleets.find((f) => f.fleet_id === id);
    if (!fleet) return [];
    const boats = fleet.rows.filter((r) => r.place !== null).sort((a, b) => b.place! - a.place!);
    if (boats.length === 0) return [];
    return Array.from({ length: boats.length + 1 }, (_, shown) => ({ fleet, boats, shown }));
  });
}
