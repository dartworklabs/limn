/** How a mark's number leaves the links near it their presses (docs/handbook/viewer.md §모바일 레이아웃). Pure. */

/** A drawn box in px. */
interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}
/** How far a number's press area may go past its drawn box on each side, in px. */
interface SideRooms {
  t: number;
  r: number;
  b: number;
  l: number;
}

/** The area two boxes share, 0 where they only touch. */
function sharedArea(first: Box, second: Box) {
  const wide = Math.min(first.x + first.w, second.x + second.w) - Math.max(first.x, second.x),
    tall = Math.min(first.y + first.h, second.y + second.h) - Math.max(first.y, second.y);
  return wide > 0 && tall > 0 ? wide * tall : 0;
}

/** Cut a number's press area back to the links it reaches, so that a press on a link outside the drawn number is the
 * link's. A link clear of the number takes the area on the side where it stands furthest off, up to its edge; a link the
 * number partly covers takes each side it sticks out on. */
function linkRooms(badge: Box, links: readonly Box[], rooms: SideRooms): SideRooms {
  const left = { ...rooms };
  for (const link of links) {
    const area = {
      x: badge.x - left.l,
      y: badge.y - left.t,
      w: badge.w + left.l + left.r,
      h: badge.h + left.t + left.b,
    };
    if (!sharedArea(area, link)) continue;
    const gaps: [keyof SideRooms, number][] = [
      ['t', badge.y - (link.y + link.h)],
      ['r', link.x - (badge.x + badge.w)],
      ['b', link.y - (badge.y + badge.h)],
      ['l', badge.x - (link.x + link.w)],
    ];
    const [side, gap] = gaps.reduce((best, next) => (next[1] > best[1] ? next : best));
    if (gap >= 0) {
      left[side] = Math.min(left[side], gap);
      continue;
    }
    if (link.y < badge.y) left.t = 0;
    if (link.y + link.h > badge.y + badge.h) left.b = 0;
    if (link.x < badge.x) left.l = 0;
    if (link.x + link.w > badge.x + badge.w) left.r = 0;
  }
  return left;
}

/** Where a number that hides more than half of a link goes instead: the shortest straight move, no longer than the
 * number is tall, to a place on the page free of every link and of the other numbers. null when it hides none, or when
 * no such place is that near: far from its mark a number no longer says whose it is. */
function stepOffLinks(badge: Box, links: readonly Box[], others: readonly Box[], page: Box): Box | null {
  if (!links.some((link) => sharedArea(badge, link) > (link.w * link.h) / 2)) return null;
  const taken = [...links, ...others];
  let nearest: Box | null = null,
    shortest = badge.h;
  for (const other of taken)
    for (const place of [
      { ...badge, x: other.x - badge.w },
      { ...badge, x: other.x + other.w },
      { ...badge, y: other.y - badge.h },
      { ...badge, y: other.y + other.h },
    ]) {
      const move = Math.abs(place.x - badge.x) + Math.abs(place.y - badge.y);
      const inside =
        place.x >= page.x &&
        place.y >= page.y &&
        place.x + place.w <= page.x + page.w &&
        place.y + place.h <= page.y + page.h;
      if (!inside || move > shortest || (nearest && move === shortest)) continue;
      if (taken.some((spot) => sharedArea(place, spot) > 0.5)) continue;
      nearest = place;
      shortest = move;
    }
  return nearest;
}

export { linkRooms, stepOffLinks };
export type { Box };
