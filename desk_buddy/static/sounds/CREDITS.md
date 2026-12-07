# Reminder sounds

The recorded reminder sounds are cut from public-domain (CC0 1.0) recordings on Wikimedia Commons. CC0 asks
for no attribution, but here is where each one came from, so a sound can be traced or replaced.

| File | Group | Source recording | Author | Edit |
|---|---|---|---|---|
| `soft-chime.wav` | Gentle | [Chime (1) Sample.wav](https://commons.wikimedia.org/wiki/File:Chime_(1)_Sample.wav) | UnKnownrNone | the strike from 0.44 s, 1 s, fade out |
| `handbell.wav` | Gentle | [415061 gsb1039 clock-chime-tubebells-handbells-vibes.wav](https://commons.wikimedia.org/wiki/File:415061_gsb1039_clock-chime-tubebells-handbells-vibes.wav) (from Freesound #415061) | gsb1039 | the third strike, 2.5 s, high-passed at 220 Hz, fade out |
| `temple-bell.wav` | Gentle | [274316 the-very-real-horst ghanta-leather-mallet-2015-05-16.wav](https://commons.wikimedia.org/wiki/File:274316_the-very-real-horst_ghanta-leather-mallet-2015-05-16.wav) (from Freesound #274316) | the_very_Real_Horst | the second strike, 2.5 s, fade out |
| `ding-ding.wav` | Attention | [406243 stubb typewriter-ding-near-mono.wav](https://commons.wikimedia.org/wiki/File:406243_stubb_typewriter-ding-near-mono.wav) (from Freesound #406243) | _stubb | the ding twice, 0.42 s apart |
| `bicycle-bell.wav` | Attention | [Bicycle-bell-1.wav](https://commons.wikimedia.org/wiki/File:Bicycle-bell-1.wav) | Soundscape_Leuphana | 1.5 s, fade out |
| `bright-bell.wav` | Attention | [Bell-ring.flac](https://commons.wikimedia.org/wiki/File:Bell-ring.flac) | qubodup | 2.5 s, fade out |
| `ding-dong.wav` | Attention | the tube-bell recording above | gsb1039 | the second and third strikes, 0.55 s apart, high-passed at 220 Hz |

All files are 16-bit mono WAV at 32 kHz, which every browser decodes. Levels are matched on each sound's first
0.4 s: gentle sounds at about -30 dBFS RMS; attention sounds as loud as a -1 dBFS peak allows, up to -16 dBFS RMS.
The built-in tones (Chime, Ping, Pop, Bell) are synthesized in `alerts.js` and sit between the two groups.

To add a sound, put a short CC0 or self-made WAV here, add a line to this table, and add it to `RECORDINGS` and
`SOUND_GROUPS` in `alerts.js`.
