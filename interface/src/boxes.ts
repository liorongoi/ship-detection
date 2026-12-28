// The rotated box around a target, from its length, width and heading, or the outline of an area.

const ROOM = 10; // metres on each side, about one pixel, so that the line does not cover the target
const DEGREE = 111_320; // metres

/** Moves, and it is known where to. */
export const heads = (target: GeoJSON.GeoJsonProperties) => target!.motion === 'moving' && target!.heading !== null;

/** Metres east and north from the target's middle. What is not known is guessed, and then `sure` is false. */
export function boxAround({ properties: target, geometry }: GeoJSON.Feature<GeoJSON.Point>): { corners: [number, number][]; sure: boolean } {
  const [lon, lat] = geometry.coordinates as [number, number];
  const outline = target!.outline as GeoJSON.Polygon | null | undefined;
  if (outline) {
    const wide = DEGREE * Math.cos((lat * Math.PI) / 180);
    return { corners: outline.coordinates[0]!.slice(1).map(([x, y]) => [(x! - lon) * wide, (y! - lat) * DEGREE]), sure: true };
  }
  const { length, width, heading } = target as { length: number | null; width: number | null; heading: number | null };
  const long = (length ?? 60) / 2 + ROOM;
  const wide = heading === null ? long : (width ?? (length ?? 60) / 6) / 2 + ROOM;
  const [sin, cos] = [Math.sin(((heading ?? 0) * Math.PI) / 180), Math.cos(((heading ?? 0) * Math.PI) / 180)];
  const places = [[-wide, long], [wide, long], [wide, -long], [-wide, -long]] as [number, number][];
  if (heads(target)) places.splice(1, 0, [0, long + 1.5 * wide]); // a point in front
  const corners = places.map(([x, y]): [number, number] => [x * cos + y * sin, y * cos - x * sin]);
  return { corners, sure: length !== null && width !== null && heading !== null };
}

/** The same on the map. */
export function boxOnMap(target: GeoJSON.Feature<GeoJSON.Point>): { ring: [number, number][]; sure: boolean } {
  const [lon, lat] = target.geometry.coordinates as [number, number];
  const { corners, sure } = boxAround(target);
  const ring = corners.map(([east, north]): [number, number] => [lon + east / (DEGREE * Math.cos((lat * Math.PI) / 180)), lat + north / DEGREE]);
  return { ring: [...ring, ring[0]!], sure };
}

/** Targets that the operator did not decline and no filter removed. */
export const isKept = ({ properties: p }: GeoJSON.Feature) => p!.review !== 'declined' && (!p!.removed || p!.review !== 'unreviewed');
