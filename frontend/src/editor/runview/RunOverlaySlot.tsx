/**
 * The run overlay slot: drawn over the canvas, never part of it. It runs the playback (reads the
 * shown Run, follows its stream and writes the overlay into the store) and draws the banner. The
 * skeleton renders it inside a layer that lets pointer events through, so each control here has
 * `pointer-events-auto`.
 */
import { ClearedNotice, RunBanner } from "./RunBanner";
import { useOpenRunFromUrl, usePlayback } from "./usePlayback";

export function RunOverlaySlot() {
  useOpenRunFromUrl();
  const playback = usePlayback();
  return (
    <>
      <RunBanner playback={playback} />
      <ClearedNotice />
    </>
  );
}
