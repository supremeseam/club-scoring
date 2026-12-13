import { describe, expect, it } from "vitest";
import { announceOrder, buildSlides } from "./awards";

const fleet = (id: number, places: (number | null)[]) => ({ fleet_id: id, fleet_name: `F${id}`, rows: places.map((place) => ({ place })) });

describe("awards announcement", () => {
  it("announces fleets in reverse results order unless an order was saved", () => {
    expect(announceOrder([1, 2, 3])).toEqual([3, 2, 1]);
    expect(announceOrder([1, 2, 3], [2, 9])).toEqual([2, 3, 1]);       // unknown ids dropped, new fleets appended
  });

  it("reveals each fleet from last to first, leaving out boats with no place", () => {
    const slides = buildSlides([fleet(1, [1, 2, null]), fleet(2, [null]), fleet(3, [2, 1, 3])], [3, 2, 1]);
    expect(slides.map((s) => s.fleet.fleet_id)).toEqual([3, 3, 3, 3, 1, 1, 1]);
    expect(slides[3].boats.map((b) => b.place)).toEqual([3, 2, 1]);
    expect(slides.map((s) => s.shown)).toEqual([0, 1, 2, 3, 0, 1, 2]);
  });
});
