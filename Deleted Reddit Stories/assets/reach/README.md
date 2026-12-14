# Reach-derived dialogue reverb

The dialogue renderer uses the Faust `re.jpverb` implementation configured by Reach's `DspNetworks/CodeLibrary/faust/FaustReverb.dsp`. Reach factory `.preset` XML values are preserved in `assets/reach/presets/`; `python/reach_reverb.py` parses the source settings directly and builds one offline Faust render per quote. Its render keeps the factory ReverbTime, Size, Diffusion, Damping, modulation, reverb EQ and wet controls. The selected factory mix and global I/O mix are applied to the dry/wet branches. The renderer uses only the Reach Faust JPVerb block and the mapped factory reverb controls; it does not recreate Reach's auxiliary delay/feedback nodes, global instrument chain, or non-reverb effects (distortion, chorus, flanger, degradation). The .preset controls remain the source of the JPVerb profile, while each DRS dialogue preset keeps its own selected post-filter.

Factory mapping (Reach original preset label):

- room -> Drums/Party next door, ReverbTime override 1.133 s, no post-filter
- hall -> Vocals/Charlet
- cave -> identical to stairwell (Synth/Eisenbahn)
- radio -> filter-only: reverb disabled, speaker band-pass retained
- muffled -> Vocals/Elliot
- mirror -> Creative/Around the head; ghosts, spirits, entities, reflections speaking
- outside -> Synth/Strategie; 5% wet control with high/low-pass retained
- wall -> Drums/Party next door; only voices explicitly coming through a wall
- basement -> Drums/Vault 313
- stairwell -> Synth/Eisenbahn
- attic -> Vocals/Aina
- car -> Synth/Standard; 0.25 s tail
- submerged -> Creative/Humanoid Machine
- dread -> intentionally excluded; retain the 50/50 dry voice + octave-down double

Each spatial quote gets its configured tail. Radio keeps the speaker filter but has no JPVerb render/tail. Outside uses a 5% wet control. Cave and stairwell share the exact preset, filters, and tail; room uses the wall reverb profile without any frequency filter and with ReverbTime set to one-third of the original room preset's 3.4 s. Car tail is 0.25 s (one quarter of its former 1 s). The renderer mixes the wet return with the quote, then peak-normalizes the processed quote to 0 dBFS. Narration and attribution stay dry.

The factory values and effect algorithm are based on https://github.com/Sinuslabs/Reach (GPL-3.0; source license included here). FaustWasm 0.19.0 compiles/renders the Faust DSP offline (LGPL-3.0; license included). Unrelated Reach effects such as distortion, chorus, flanger, and degradation are not applied to dialogue.

Install the offline renderer from the DRS project directory with `npm install`; runtime dependency is `@grame/faustwasm` 0.19.0. Run `python python/render_reach_dialogue_fx_test_pass.py` to regenerate one listening sample per dialogue preset and its verification manifest.
