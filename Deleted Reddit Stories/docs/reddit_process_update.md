Hi guys!

I just wanted to give you an idea of what I do to create these videos - the whole process from top to bottom, so you know exactly where the time goes. The bulk of it is stuff I do myself.

# Thumbnails

I WAS using AI generated thumbnails as I believe they just look much better - HOWEVER given the rules of this sub and the recommendations from a few people I've now only got **SEMI-AI thumbnails**.

From now on, all of them will just have 1 picture of the "monster" or "person" or whatever for the final story per episode, and then I'm manually putting a Canva template on top with the reddit logo, text and old-school CRT screen overlay thing on top manually.

I won't go back and do them for all the previous stories, but all stories from here on out will have the custom human-designed template on top of a generated image. I hope that's okay - it's not perfect as I don't have the time given all the other aspects of each video to draw anything (and I also can't draw for shit). I hope this warrants enough manual work in that sense to be able to continue to contribute here and narrate stories for you guys! You're an awesome community and I love reading your stories!

# Music

Last night I recorded about 1.5 hours of custom songs in Ableton - **33 tracks in total, 94.6 minutes of material** - using my Midi keyboard + a bunch of VST plugins for piano, synth, orchestral stuff, etc etc. It took me **9 hours** to get all the music done and I was up all night - but with that said, I'm so so happy with the final outcome.

No longer using royalty-free stuff from Pixabay (that was still getting copyright flagged for some reason) is going to be a game changer. The set breaks down roughly into:

- **dark ambient beds** that sit under the narration
- **tension risers and stingers** built for the scares
- **melodic pieces** (piano + synth + light orchestral) for the quieter beats

Every episode from here on out gets scored with my own tracks exclusively. No stock music, no library loops.

# Sound Effects

Every episode also gets its own custom **sound design pass** built around the story itself. Right now the library sits at **153 unique sounds**, split into:

- **111 one-shot sound effects** - footsteps, door creaks, impacts, hits, whooshes, foley, general one-off stings
- **42 ambient loops** - wind, rain, traffic, hospital hum, distant thunder, ticking clocks etc, used as continuous beds under a scene

A funny thing that came out of organising all of it: **14 of the sounds I'd originally filed as one-shots were actually loops in disguise** - continuous or repeating sounds like thunder rolling, water dripping, a ticking clock, a heartbeat, insects buzzing - so they got moved across into the ambience set where they belong. A handful of my very earliest test loops also got cleaned out and deleted in the tidy-up, so the count above is the real, current one, not a running guess.

For all new, unpublished episodes, every active final-render stem (voice including expression-tag/instruction TTS, one-shot SFX, ambience and music) is peak-normalized to **0 dBFS in the final FFmpeg graph only**, with source WAVs preserved. Layer targets are **voice 0 dB**, **one-shot SFX -7 dB**, **ambience -18 dB (ducking to -20 dB under speech)**, and **music -18 dB (ducking to -21 dB under speech)**. One-shot cues keep 300 ms fades, ambience keeps its 3-second edge fades and loop crossfade, and music keeps 5-second fades. Each episode records measured input peaks and final normalization gains in `render_chunks/audio_layer_levels.json`; the final-render checklist fails if the values or normalization proof are missing. Existing published episodes are not retrofitted.

Since episode 25 this sound design pass runs on every single episode.

# Animation

I had my friend draw up a bunch of assets and I use a special tool that automatically lip-syncs all the different mouth shapes, decides on which eye shapes suit the emotion etc etc. It's **NOT AI generated video** but actual transparent PNGs that the tool listens to my voice and uses python to do the animation based off an analysis in the sound + text captions to see which words, which letters match which mouth shapes, and then uses the audio to determine the timing of when it should change the assets, etc.

It's pretty complex and this alone took me around **2 weeks** to dial it in. The backgrounds behind the animated character however, are generated video - as I'd have no idea where to even START with getting a custom animated background type thing - but I'm not opposed to looking into it in the future!

---

Anyway, I just wanted to give you guys an idea of what I do to make these videos. It's a lot of hands-on work outside of actually narrating, and I'm still learning and improving every episode. Thanks for reading and for being such a great community to make these for - love reading all your stories, and I'll keep them coming.
