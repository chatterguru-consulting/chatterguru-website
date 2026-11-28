# Hear it in my voice

The Learn page can offer an optional personalized narration of a short
excerpt from the nearest-neighbour association lesson. Chatterguru's
founder narration stays the default. The pilot uses the same excerpt,
caption text, and diagrams for each learner.

## Private pilot

Test with invited learners and a local or privately reachable runner. The
site can show the controls and stream the finished video while the runner
performs synthesis. This plan leaves hosting and public enrollment for a
later decision.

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
4. The runner generates speech by sentence and aligns captions to that
   reading. It copies the existing picture track when the speech fits its
   timing. If a diagram needs more time, the lesson builder adjusts the
   scene duration before the runner assembles a captioned MP4.
5. The existing player loads the personalized MP4 and its corresponding
   captions through a private, expiring playback link. The link checks
   the invited session on access, including browser requests made when
   seeking.

## Recording and playback lifetime

Explain the retention period before the learner records. Keep voice samples
and consent recordings in private job storage and remove them after rendering
or when the job ends in failure or cancellation. Keep the personalized video
and captions only for the pilot's stated playback period. The delete control
revokes playback and removes the remaining job files immediately. Set the
same expiry for video and captions. Keep job status and timing for debugging
without including voice content or playback tokens in logs.

## Pilot checks

| Check | Expected result |
| --- | --- |
| Open the excerpt or decline consent | The founder narration plays without requesting a recording. |
| Record, review, and cancel | No sample is sent before submission. Cancellation stops queued or running work and clears its files. |
| Submit an invalid or oversized sample | The learner sees a usable error and can retry. No playback file is created. |
| Play, seek, pause, and resume | The learner hears the right sentence at the right diagram. Captions stay in sync at normal and faster playback speeds. |
| Open another learner's link | The runner denies both media and caption access, including direct and Range requests. |
| Delete the output or pass its expiry | The video and captions are unavailable on a fresh request and remaining private files are gone. |
| Stop a failed or stalled render | The job ends with a clear status and removes partial files. Founder narration remains available. |

## Follow-up

Pre-render alternate narrations for invited speakers who explicitly approve
public use of their synthesized voice in Chatterguru tutorials. Let each
speaker review a preview before release and agree on how to withdraw future
use. Show those approved voices in a narrator menu, with the founder as the
default. Give each public narration its own timed captions and suitable
disclosure beside the player.
