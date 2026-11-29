# Hear it in my voice

The private Learn preview offers optional personalized narration of a short
excerpt from the nearest-neighbour association lesson. Chatterguru's
founder narration stays the default. The pilot uses the same excerpt,
caption text, and diagrams for each learner.

## Private pilot

Test with an invite code and a local runner or the private Tailscale
preview. The recording controls appear only on the private preview.

1. The learner selects **Hear it in my voice** and sees how the recording
   will be used and when it will be deleted. They confirm that it is
   their own voice and give permission to synthesize it for this lesson.
2. They read a brief consent statement and record a short sample. They
   can listen, re-record, or cancel before sending anything to the
   private runner. The learner can also return to the founder narration
   at any time.
3. The runner accepts a job for the fixed excerpt from an invited
   session. It bounds recording size and duration, limits concurrent
   jobs, and imposes a render deadline. It rejects arbitrary narration
   text and uses the lesson script. The page shows progress and offers
   cancellation.
4. The runner generates speech by sentence and renders the diagrams and
   captions with timings from that reading.
5. A player on the same page loads the personalized MP4 and captions.
   The browser requests both with the private job key and plays local
   copies. The learner can still play the original lesson.

## Recording and playback lifetime

The controls show retention before recording begins. Voice and consent
recordings are passed to the local renderer in memory. The pilot uses the
learner's own-voice confirmation and records their spoken permission.
It keeps the personalized video and captions available for up to twenty
minutes. Deleting the preview revokes the job and clears playback copies
from the page. Logs omit recordings and playback keys.

## Pilot checks

| Check | Expected result |
| --- | --- |
| Open the excerpt or decline consent | The founder narration plays without requesting a recording. |
| Record, review, and cancel | No sample is sent before submission. Cancellation stops queued or running work and clears its files. |
| Submit an invalid or oversized sample | The learner sees a usable error and can retry. No playback file is created. |
| Play, seek, pause, and resume | The learner hears the right sentence at the right diagram. Captions stay in sync at normal and faster playback speeds. |
| Open a job URL without its key | The runner denies both video and caption requests. |
| Delete the output or pass its expiry | The video and captions are unavailable on a fresh request and remaining private files are gone. |
| Stop a failed or stalled render | The job ends with a clear status and removes partial files. Founder narration remains available. |

## Follow-up

Pre-render alternate narrations for invited speakers who explicitly approve
public use of their synthesized voice in Chatterguru tutorials. Let each
speaker review a preview before release and agree on how to withdraw future
use. Show those approved voices in a narrator menu, with the founder as the
default. Give each public narration its own timed captions and suitable
disclosure beside the player.
