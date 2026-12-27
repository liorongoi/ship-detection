// The rotated box around a target, from its length, width and heading.

const ROOM = 10; // metres on each side, about one pixel, so that the line does not cover the target
const DEGREE = 111_320; // metres

/** Moves, and it is known where to. */
export const sails = (target: GeoJSON.GeoJsonProperties) => target!.motion === 'moving' && target!.heading !== null;

/** Metres east and north from the target's middle. What is not known is guessed, and then `sure` is false. */
export function boxAround(target: GeoJSON.GeoJsonProperties): { corners: [number, number][]; sure: boolean } {
  const { length, width, heading } = target as { length: number | null; width: number | null; heading: number | null };
  const long = (length ?? 60) / 2 + ROOM;
  const wide = heading === null ? long : (width ?? (length ?? 60) / 6) / 2 + ROOM;
  const [sin, cos] = [Math.sin(((heading ?? 0) * Math.PI) / 180), Math.cos(((heading ?? 0) * Math.PI) / 180)];
  const places = [[-wide, long], [wide, long], [wide, -long], [-wide, -long]] as [number, number][];
  if (sails(target)) places.splice(1, 0, [0, long + 1.5 * wide]); // a end
  const corners = places.map(([x, y]): [number, number] => [x * cos + y * sin, y * cos - x * sin]);
  return { corners, sure: length !== null && width !== null && heading !== null };
}

/** The same on the map. */
export function boxOnMap(target: GeoJSON.Feature<GeoJSON.Point>): { ring: [number, number][]; sure: boolean } {
  const [lon, lat] = target.geometry.coordinates as [number, number];
  const { corners, sure } = boxAround(target.properties);
  const ring = corners.map(([east, north]): [number, number] => [lon + east / (DEGREE * Math.cos((lat * Math.PI) / 180)), lat + north / DEGREE]);
  return { ring: [...ring, ring[0]!], sure };
}

/** Targets that the operator did not decline and no filter removed. */
export const isKept = ({ properties: p }: GeoJSON.Feature) => p!.review !== 'declined' && (!p!.removed || p!.review !== 'unreviewed');
