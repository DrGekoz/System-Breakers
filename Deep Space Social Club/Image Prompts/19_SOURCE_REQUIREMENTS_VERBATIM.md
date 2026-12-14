more 'hero_image_prompt_templates' ---- I will give you a bunch of them, and you can format them so they work very nicely, some of them can use the 'ps2 box' thing as ref and some not ---- it will present all of them to the LLM as part of the pipeline fo r the LLM to decide which style template is best suited for the video title it is given - and then once it decides, it will be given again with the video title as well to ensure that the LLM can customize it to get even closer to the video title - and then use THAT image prompt that the pipeline receives from the LLM in order to generate the thumbnail/hero image ------ ensure this pipeline is perfect, wire it up - do what you have to do - focus on this and ensure it is absolutely complete before returning to your goal - ignore 'goal' prompts until this is done - add it to the kanban (formidably, with ALL text in tact as part of the kanban description) and ensure it gets completed formidably at some point even if you stray back to kanban goal ----- here are the new prompts -------------- :::::  MASTER DSSC HERO PROMPT TEMPLATE
(Use this entire block for your tool call)

A single, highly detailed, cinematic 16:9 retro line-art illustration serving as the hero image for a Deep Space Social Club episode titled "{{EPISODE_TITLE}}". The artwork must perfectly synthesize the energy of the title with the visual language established by the provided style reference (`ps2-box-art.jpg`).

**CORE SUBJECT:** Exactly one faceless Club Operator, full body, using `club_operator_full_body.png` as the definitive identity and silhouette reference. The head must be a floating sacred cosmic object/reliquary (no human face). Crucially, maintain the premium retro-futurist aesthetic: headphones with walnut wood earcups, espresso leather, gunmetal hardware, and restrained cyan/violet/amber/magenta lighting accents.

**SCENE DIRECTION:** Place the operator within or beside a late-night 1990s setting that directly reflects the episode's theme (e.g., if the title is "Static Bloom," place them in a heavily digitized arcade; if it's "Cosmic Drift," use a neon transmission room). The composition must feel like an original piece of high-end, late-90s Japanese game box art print design, mirroring the texture and layout complexity of `ps2-box-art.jpg`.

**GRAPHIC LANGUAGE:** The entire image MUST be rendered in retro line-art style: confident, heavy ink outlines, visible halftone shading patterns, screen-print texture overlay, cel-shaded colour blocks, hand-drawn accent marks, subtle print misregistration, CRT/VHS scanline softness, controlled film grain, and a distinct late-1990s palette.

**TITLE INTEGRATION & DETAILS:**
1.  **Title Interpretation:** The scene must visually *tell* the story of "{{EPISODE_TITLE}}". (e.g., If the title is "Neon Echoes," show glowing sound waves emanating from the operator or reflections bouncing off metallic surfaces).
2.  **Design Motifs:** Integrate era-authentic 90s graphic details: a clearly visible retro barcode, sticker shapes, technical labels, fake catalog marks, geometric borders, angular arrows, tiny UI glyphs, and motifs referencing cassettes/arcade cabinets/automotive culture.
3.  **Sacred Geometry:** Embed original fictional sacred/conspiracy insignia naturally into the environment (signage, wall decals, or operator's clothing).

**COMPOSITION & LAYOUT:**
*   **Aspect Ratio:** 16:9 Landscape.
*   **Focal Hierarchy:** The Club Operator must be immediately readable and unobstructed.
*   **Left-Side Frame:** Dedicate the left side of the artwork to a prominent, fictional retro game banner/logo element (like the PlayStation logo on the reference). This graphic must include minimal, legible text relevant to the title.
*   **Barcode Placement:** The barcode must be clearly visible near this left-side banner.

**NEGATIVE CONSTRAINTS (STRICTLY AVOID):** Photorealism, modern commercial UI elements, rounded car shapes, generic helmets, human eyes/mouth on the head-object, extra people/crowd/duplicates, watermarks, random large blocks of text, illegible fake logos.
 ---------------------------------------------- ALL OF THEM MUST USE LINE-ART ILLUSTRATION STYLE THOUGH ---------------------- A single, highly detailed, cinematic 16:9 retro line-art illustration serving as the hero image for a Deep Space Social Club episode titled "{{EPISODE_TITLE}}". The artwork must perfectly synthesize the title's energy with the visual language of an intensely glowing orange/red solar horizon over cracked, arid terrain.

**CORE SUBJECT:** Exactly one faceless Club Operator, full body, using `club_operator_full_body.png` as the definitive identity and silhouette reference. The head is a floating sacred cosmic object/reliquary. Maintain premium retro-futurist headphones (walnut wood earcups, espresso leather, gunmetal hardware) and restrained cyan/violet/amber/magenta lighting accents, heavily dominated by deep orange/red hues.

**SCENE DIRECTION:** Place the operator seated cross-legged on a cracked, textured ground plane, facing a vast, glowing orange horizon punctuated by two distinct cosmic spheres (one large, one smaller). The atmosphere should feel hot and ancient.

**GRAPHIC LANGUAGE:** Entire image must be retro line-art: confident ink outlines, heavy halftone shading, screen-print texture, cel-shaded colour blocks, hand-drawn accents, subtle misregistration, CRT/VHS softness, controlled grain, and a late-1990s palette dominated by deep oranges, reds, and purples.

**TITLE INTEGRATION & DETAILS:**
1.  **Title Interpretation:** The scene must convey the title's theme (e.g., if "Solar Flare," emphasize the intense glow; if "Dust Echoes," show subtle heat distortion lines rising from the ground).
2.  **Design Motifs:** Include era-authentic 90s details: visible barcode, scanlines across the horizon line, sticker shapes on the operator's robe/mat, technical labels referencing planetary data, geometric borders framing the sky, and angular arrows pointing toward the spheres.
3.  **Sacred Geometry:** Integrate original fictional sacred insignia into the texture of the cracked ground or subtly within the cosmic sphere outlines.

**COMPOSITION & LAYOUT:** 16:9 landscape. Operator is centered in the midground. The vast orange sky/horizon must dominate the background, creating a strong sense of scale. Ensure the operator and the two spheres are perfectly readable even when cropped for thumbnails. ------------------------------------ EACH OF THEM WHEN SENT TO THE LLM FOR IT TO DECIDE WHICH TEMPLATE TO USE SHOULD ONLY USE THE TEMPLATE NAME ITSELF, NOT THE ENTIRE PROMPT - BUT THE TEMPLATE NAME SHOULD BE COMPREHENSIVE ENOUGH FOR IT TO UNDERSTAND WHAT IT IS CHOOSING BETWEEN - CHANGE F:\aaaaaVIBECODING\System Breakers\Deep Space Social Club\hero_prompt_template.txt FILE NAME AND PIPING TO SOMETHING MORE ACCURATE AND FORMIDABLE FOR IT TO BE ABLE TO CHOOSE FROM AS WELL PLEASE ---- and put them ALL including the original hero_prompt_tempate.txt (renamed) into an 'Image Prompts' folder ------------------------------------------ Create a directory for Deep Space Social Club hero-image prompt templates.

Each template is NOT a final image-generation prompt. It is an art-direction template that will later be supplied to an LLM together with a variable episode title:

{{EPISODE_TITLE}}

The downstream LLM must interpret the title and transform the template into one highly specific final image prompt for GPT-Image-2.

GLOBAL CHARACTER RULE:

Every template must use `club_operator_full_body.png` as the definitive character identity reference.

The Club Operator must remain recognizably consistent across every generated hero image:

- Exactly ONE Club Operator unless a template explicitly says the operator appears only once as a distant silhouette.
- Full-body or substantially full-body whenever composition permits.
- Never generate additional people, humanoids, crowds, duplicate operators, reflected duplicates, statues shaped like people, or background characters.
- Faceless.
- Head is the same floating black sacred cosmic reliquary/orb seen in `club_operator_full_body.png`.
- Preserve its elongated vertical golden aperture, subtle sacred-geometric engraving, small central internal amber light, and ornamental gold details.
- Preserve the premium oversized headphones:
  - walnut/dark wood earcups
  - black/espresso leather
  - gunmetal construction
  - restrained cyan/blue/violet illuminated rings
- Preserve the Operator's sophisticated black tailored clothing, dark burgundy undertones, understated gold jewelry/details, black gloves and footwear.
- Clothing may be contextually adapted into a coat, cloak, robe, exploration garment, seated outfit, etc., BUT must retain clear visual DNA from the original character.
- Do NOT replace the Operator with the pyramid-headed figures, hooded figures, astronauts or other characters shown in the style-reference images.
- The other reference images define visual worlds, composition, atmosphere, colour, texture, surrealism and graphic language ONLY.

GLOBAL TITLE-ADAPTATION RULE:

The downstream LLM must first infer from {{EPISODE_TITLE}}:

1. primary emotion
2. implied environment
3. scale
4. motion
5. temperature
6. time of day
7. dominant colour family
8. symbolic object or phenomenon
9. whether the title feels serene, mysterious, dangerous, nostalgic, euphoric, lonely, mechanical, celestial or psychedelic

It must then customize:
- environment
- operator pose
- lighting
- celestial phenomena
- props
- foreground
- background
- colours
- graphical motifs
- sacred geometry
- 1990s design elements
- atmosphere
- implied visual story

The final result must NEVER look like the episode title was merely pasted onto a generic background.

GLOBAL VISUAL IDENTITY:

Every final prompt should produce:
- 16:9 landscape YouTube hero artwork
- premium album-cover quality
- retro-futurism
- late-1980s through late-1990s speculative illustration
- psychedelic science fiction
- sacred/cosmic mysticism
- vintage animation and European/Japanese sci-fi illustration influence
- confident ink drawing
- cel-painted forms
- screen-print and halftone textures
- subtle analogue imperfections
- restrained CRT/VHS softness when appropriate
- sophisticated composition rather than generic AI fantasy art
- strong readable silhouette at thumbnail size
- visual depth with foreground, midground and background
- no photorealistic human faces
- no typography containing the episode title unless specifically requested
- no random meaningless AI text
- no generic cyberpunk city unless strongly justified by the title

The templates below should each be stored as individual `.md` or `.txt` files.

The downstream LLM's OUTPUT must contain ONLY the completed image-generation prompt. ----------------------------------- Create one final GPT-Image-2 prompt for a Deep Space Social Club episode titled:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
PRISMATIC TRANSMISSION / COSMIC SIGNAL

Create a single highly detailed cinematic 16:9 retro-psychedelic illustration in which the Club Operator is interacting with a monumental beam of spectral light.

CORE SUBJECT:
Use `club_operator_full_body.png` as the definitive character reference.

Exactly one Club Operator.

Never replace the Operator with the hooded figures from the visual references.

The Operator's sacred black-and-gold cosmic reliquary head and premium headphones must remain immediately recognizable.

SCENE CONCEPT:
Interpret the episode title as some form of mysterious transmission, frequency, revelation, memory, signal, emotional wavelength or dimensional phenomenon.

A powerful geometric band of spectral light should cross or penetrate the environment.

Depending on the title, the beam may:
- emerge from the Operator's reliquary
- enter the reliquary
- cross behind the Operator
- connect the Operator to a distant celestial object
- refract through a floating crystal
- disappear through a portal
- divide the landscape
- bend unnaturally through space
- fragment into several frequency bands

Avoid automatically using a literal rainbow unless the title supports it. The spectral beam can instead use cyan, violet, amber, magenta, infrared red, ultraviolet blue or a restricted synthetic spectrum.

TITLE INTERPRETATION:
Make the exact visual behaviour of the signal metaphorically correspond to {{EPISODE_TITLE}}.

Examples:
- Echo / Repeater / Memory -> beam repeats into progressively weaker copies
- Drift -> beam slowly bends off-axis
- Static -> beam partially fragments into analogue interference
- Threshold -> beam enters a distant doorway or portal
- Afterglow -> beam has already disappeared, leaving luminous residue
- Lost Frequency -> beam breaks before reaching its target
- Alignment -> beam perfectly intersects several celestial bodies

ENVIRONMENT:
Choose a title-appropriate surreal landscape:
alien shoreline, moon plateau, empty desert, mountaintop, forgotten observatory, impossible salt flat, cosmic canyon, abandoned transmission station, dimensional plain or similar.

GRAPHIC LANGUAGE:
Late-1990s psychedelic sci-fi illustration:
- crisp ink contours
- handmade screen-print texture
- halftone gradients
- cel-shaded surfaces
- tiny star fields
- analogue colour bleed
- subtle chromatic misregistration
- restrained VHS/CRT softness
- hand-painted celestial forms
- intricate cosmic textile-like textures
- elegant sacred geometry

DESIGN MOTIFS:
Integrate a few subtle 90s scientific/graphic elements:
- wavelength diagrams
- orbital lines
- registration marks
- geometric targeting symbols
- tiny barcode
- calibration marks
- technical arrows
- fictional frequency notation
- small coordinate-like labels
- thin modular borders

Do not clutter the image.

COMPOSITION:
The Operator should occupy roughly 15-30% of the frame.

Use enormous environmental scale.

The beam must create a strong directional composition through the image.

Maintain a readable Operator silhouette at thumbnail size.

No additional people.

No visible episode-title typography.

The final prompt must be highly specific about composition, pose, colour palette, lighting, environment and the visual manifestation of {{EPISODE_TITLE}}. ------------------------------------ Create one final GPT-Image-2 hero-image prompt for:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
SUSPENDED HORIZON / LEVITATION

Use `club_operator_full_body.png` as the immutable identity reference.

Exactly one Club Operator.

SCENE:
Place the Operator suspended slightly above a vast natural landscape.

The levitation should feel mysterious and contemplative rather than superhero-like.

Possible environments should be selected according to the title:
- windswept ocean cliff
- endless cloud shelf
- salt flat
- alien grassland
- black volcanic beach
- strange desert
- frozen lake
- moonlit valley
- high mountain basin
- distant planetary shoreline

The environment must strongly interpret {{EPISODE_TITLE}}.

Create one extraordinary celestial or optical event tied to the title:
- impossibly low moon
- split sun
- glowing atmospheric ring
- distant aurora
- geometric eclipse
- enormous cloud aperture
- horizon-wide signal
- fractured light column
- strange planet
- luminous atmospheric distortion

POSE:
Operator floating upright or gently inclined.

Hands and body posture should reflect the title:
meditative, receiving, observing, surrendering, reaching, guarding, listening or drifting.

Keep the sacred orb/reliquary head and headphones unchanged.

VISUAL STYLE:
Dreamlike retro science-fiction album illustration combining:
- late-70s surrealism
- 80s speculative art
- 90s electronic-music artwork
- painterly celestial backgrounds
- inked figure contours
- analogue film softness
- grain
- subtle halftone printing
- controlled psychedelic colour separation

Avoid generic glossy digital fantasy.

COMPOSITION:
Strong horizon line.

Huge negative space.

Small-to-medium Operator against overwhelming landscape.

One unmistakable visual idea.

No text.

No other humans or creatures.

Make the final image feel like a recovered frame from an impossible 1990s science-fiction film. ---------------------------------------- Create one highly specific final GPT-Image-2 prompt for the episode:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
SOLAR RELIC / ANCIENT DESERT

Use `club_operator_full_body.png` as the definitive Operator reference.

Exactly one Operator.

SCENE:
Interpret {{EPISODE_TITLE}} as an ancient astronomical ritual occurring within a gigantic arid planetary landscape.

The Operator stands, kneels, sits or walks through:
- cracked desert
- rust-red canyon
- wind-carved plateau
- dried basin
- ancient extraterrestrial ruin
- ochre dune field
- petrified landscape

Choose whichever most strongly matches the title.

One primary glowing celestial object must become the visual metaphor for the title.

Possible manifestations:
- tiny artificial sun hovering above the Operator's palm
- black sun
- eclipsed sphere
- levitating star fragment
- glowing orb half-buried in sand
- miniature planet
- distant double suns
- spherical portal

Do NOT automatically have the Operator hold an orb. Adapt the interaction intelligently.

TITLE-DRIVEN DETAILS:
Make erosion, heat haze, wind, shadows, footprints, dust, cracks, astronomical alignment and celestial scale react to the episode title.

Examples:
"Last Light" -> dying amber sphere and enormous lengthening shadow.
"Signal Burn" -> scorching linear patterns cut into the desert.
"Ancient Frequency" -> circular wave patterns preserved in stone.
"Red Silence" -> vast empty rust landscape with muted blood-red sky.

STYLE:
Premium vintage sci-fi line-art:
- Moebius-adjacent clarity without directly copying an artist
- thin expressive ink
- flat cel colour
- desaturated ochre and rust
- deep black
- selective luminous colour
- subtle paper grain
- screen-print imperfections
- surreal scale
- clean silhouettes

SACRED GEOMETRY:
Use restrained fictional symbols carved into rock, buried structures, orbital markings or shadows.

No generic occult pentagrams.

COMPOSITION:
Operator in lower or middle third.
Huge desert.
Massive sky.
Strong shadow shape.
One celestial focal point.

No text.
No other humans. --------------------------------------------------- Generate one completed GPT-Image-2 prompt for:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
THE OBSERVER / IMPOSSIBLE OVERLOOK

Exactly one Club Operator using `club_operator_full_body.png`.

The Operator is viewed primarily from behind or in three-quarter rear view, looking across a gigantic landscape.

The Operator must remain identifiable through:
- black tailored silhouette
- sacred reliquary head
- premium headphones
- gold details
- restrained cyan/violet illumination

SCENE:
Translate the title into a remote panoramic environment.

Possible settings:
- mountain summit
- observatory ridge
- alien valley
- planetary coastline
- dead forest
- crater rim
- enormous abandoned megastructure
- cosmic canyon
- ruined satellite field
- frozen plateau

The background should contain one distant mystery associated with {{EPISODE_TITLE}}:
- anomalous light
- impossibly shaped mountain
- alien structure
- enormous celestial alignment
- dimensional fracture
- distant illuminated settlement
- giant ring
- dark monolith
- strange weather formation

MOOD:
Isolation without horror.
Curiosity.
Wonder.
Quiet significance.
The feeling of discovering something that should not exist.

STYLE:
Retro illustrated science fiction with:
- fine contour drawing
- heavy blacks
- analogue print texture
- limited palette
- painted sky
- subtle star stippling
- vintage book-cover composition
- occasional VHS colour contamination
- restrained psychedelic accents

Use title-dependent palette rather than forcing neon.

COMPOSITION:
Operator occupies only 10-20% of image height when appropriate.

Landscape is the true spectacle.

Foreground elements should frame the figure.

Create strong visual depth through at least three distinct planes.

No second person.
No text.
No random UI overlay unless it improves the particular title. ------------------------------------------------------------------- Create the final image-generation prompt for:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
COSMIC STORM / REALITY WEATHER

Exactly one Club Operator, based exclusively on `club_operator_full_body.png`.

SCENE:
Place the Operator inside a vast extraterrestrial environment undergoing an impossible astronomical or atmospheric event.

The visual phenomenon must embody the meaning of {{EPISODE_TITLE}}.

Potential phenomena:
- fragmented moons
- enormous arcs of planetary debris
- slow gravitational storm
- ribbons of metallic cloud
- levitating stones
- orbiting fragments
- collapsing horizon
- warped star field
- inverted lightning
- spectral dust
- geometric aurora
- celestial whirlpool

Avoid making every image an apocalypse. It may be peaceful, eerie or beautiful.

OPERATOR:
The Operator's coat or clothing may extend into a dramatic wind-swept cloak while preserving the elegant black tailored identity.

Head reliquary and headphones remain intact.

Pose should show the Operator responding physically to the environment.

GRAPHIC STYLE:
Intricate retro cosmic illustration:
- ink-and-gouache feeling
- analogue painted background
- complex hand-rendered sky
- rough rock textures
- sharp black silhouettes
- subtle halftone
- film grain
- restrained glowing accents
- tactile pre-digital science-fiction artwork

TITLE ADAPTATION:
The downstream LLM must invent a different phenomenon for each episode instead of relying on generic galaxies.

COMPOSITION:
Wide cinematic frame.
Foreground environmental details.
Operator in midground.
Gigantic sky phenomenon occupying upper half or more.

Use asymmetry and scale.

No typography.
Exactly one character. ------------------------------------------------------------- Create one complete GPT-Image-2 hero-art prompt for:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
ORBITAL SANCTUARY / RETRO SPACE INTERIOR

Use `club_operator_full_body.png`.

Exactly one Club Operator.

Place the Operator inside an elaborate retro-futuristic observation vessel, orbital lounge, astronomical listening room or mechanical sanctuary.

The room should feel handcrafted rather than like generic modern spaceship concept art.

ARCHITECTURE:
Use title-driven combinations of:
- enormous circular observation window
- exposed mechanical rings
- analogue switches
- brass/copper machinery
- strange scientific instruments
- botanical terrariums
- planetary specimens
- old CRT displays
- optical lenses
- tape machines
- celestial globes
- mechanical star maps
- suspended cables
- hand-labelled equipment

The machinery should look speculative, elegant and slightly impossible.

OPERATOR:
May be seated, reclining, standing at a console, examining an object or quietly listening.

Preserve sacred reliquary head and headphones.

The Operator should look perfectly at home in this environment.

VIEW THROUGH WINDOW:
Create a cosmic scene uniquely tied to {{EPISODE_TITLE}}:
planet, nebula, deep-space void, distant artificial structure, eclipse, asteroid field, impossible constellation, cosmic ocean, etc.

STYLE:
European/Japanese 1980s-90s science-fiction illustration:
- highly controlled linework
- complex machinery
- cel-painted colours
- dark void backgrounds
- warm oxidized reds
- muted cyan
- cream
- burgundy
- mechanical blue
- analogue printing grain
- hand-painted highlights

No sterile white NASA aesthetic.

COMPOSITION:
Circular machinery should naturally frame the Operator.

Keep plenty of dark negative space.

Thumbnail must clearly read as:
ONE COSMIC OPERATOR INSIDE AN IMPOSSIBLE SPACE MACHINE.

No text unless tiny fictional equipment markings. ------------------------------------------------------ Create a final GPT-Image-2 prompt for:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
CRT WORLD / ANALOGUE DIMENSION

Exactly one Club Operator based on `club_operator_full_body.png`.

The entire environment should appear as though reality itself is being viewed through damaged late-1990s video hardware.

Do NOT simply place a VHS filter on an ordinary image.

Instead integrate analogue-video behaviour spatially into the world.

Possible title-driven distortions:
- scanlines bending around terrain
- RGB colour channels separating around celestial objects
- tracking errors slicing through mountains
- CRT phosphor glow in clouds
- horizontal sync tears opening portals
- ghosted duplicate horizons
- interference waves crossing water
- magnetic colour bleeding
- raster grids embedded into the ground
- waveform contours surrounding the Operator

Do not duplicate the actual Operator.

The distortion may leave trailing light or afterimages, but there must still be exactly one physical character.

PALETTE:
Choose title-specific colours, but this archetype particularly suits:
- electric violet
- deep ultramarine
- phosphor cyan
- magenta
- acid green accents
- black

STYLE:
Experimental 1990s electronic-media artwork:
- CRT raster
- VHS tracking
- posterized colour
- screen-print texture
- photocopy grain
- line-art contours
- retro computer-video artefacts
- analogue noise
- deliberately imperfect registration

SACRED GRAPHICS:
A restrained geometric calibration symbol, signal reticle, orbital crosshair or waveform can intersect the environment.

Avoid covering the Operator's face/reliquary with meaningless graphics.

COMPOSITION:
Bold, graphic, minimal and immediately readable.

No title text.
No additional figures. ----------------------------------------------------------------------------- Create one completed GPT-Image-2 prompt for the Deep Space Social Club episode:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
THE WATCHER / CELESTIAL THRESHOLD

Exactly one Club Operator from `club_operator_full_body.png`.

SCENE:
Place the Operator alone in a strange barren environment under an enormous cosmic symbol or astronomical entity.

The entity should be title-specific.

It might resemble:
- enormous luminous eye
- eclipsed star surrounded by geometric rays
- dark circular portal
- impossible halo
- iris-like nebula
- orbital machine
- giant sacred lens
- concentric celestial rings
- artificial moon

If an eye is used, render it as symbolic and cosmic rather than anatomically grotesque.

ENVIRONMENT:
Minimal lunar wasteland, pale desert, salt field, mirror lake, cratered terrain or abstract planetary plain.

The title determines which.

OPERATOR:
Small relative to the cosmic phenomenon.

Pose:
observing, approaching, waiting, listening, kneeling, standing at a threshold or walking toward it.

STYLE:
Mystical retro animation background:
- clean ink outlines
- broad flat colour
- pale mineral terrain
- massive black sky
- subtle pastel accents
- analogue cel texture
- screen-printed grain
- sparse stars
- restrained psychedelic sacred geometry

MOOD:
Awe, mystery and cosmic intelligence rather than horror.

COMPOSITION:
Use extreme negative space.

Cosmic entity high above.
Operator lower middle.
Strong vertical relationship between them.

Reflection or shadow may reinforce the alignment.

Do not generate additional people.

No title typography. ---------------------------------------------------------- Create one highly detailed final GPT-Image-2 prompt for:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
COSMIC CITADEL / LOST CIVILISATION

Use `club_operator_full_body.png`.

Exactly one Operator.

SCENE:
The Operator discovers or approaches a colossal retro-futurist extraterrestrial structure.

The architecture must visually interpret the episode title rather than defaulting to one castle.

Possible forms:
- impossible observatory
- ancient listening station
- monumental radio cathedral
- geometric archive
- abandoned transmission fortress
- stepped alien city
- giant antenna complex
- planetary monastery
- machine temple
- cosmic library
- tower built around an astronomical object

ARCHITECTURAL LANGUAGE:
Blend:
- 1970s speculative sci-fi
- 1980s space opera illustration
- 1990s videogame manual artwork
- geological forms
- analogue radio machinery
- massive dishes
- towers
- antennae
- carved geometry

Avoid generic fantasy castle architecture.

TITLE CUSTOMIZATION:
The building's geometry, state of decay, lighting, surrounding celestial bodies and environmental conditions must embody {{EPISODE_TITLE}}.

Examples:
"Silent Receiver" -> enormous dead radio dishes.
"Last Broadcast" -> single illuminated antenna atop an abandoned complex.
"Gravity Archive" -> floating sections of architecture.
"Amber Memory" -> warm glowing windows embedded throughout ancient orange stone.

STYLE:
Detailed hand-inked science-fiction panorama:
- warm orange/rust architecture
- dark blue or black cosmos
- cel-painted planets
- clean black linework
- halftone shadows
- analogue print texture
- tiny mechanical details
- strong scale contrast

COMPOSITION:
Operator small in foreground or midground.

Monumental structure dominates frame.

One or two celestial bodies may provide graphic balance.

No people other than Operator.
No title text. ------------------------------------------ Create one final GPT-Image-2 hero prompt for:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
BLACK PYRAMID / FORBIDDEN TRANSMISSION

Use `club_operator_full_body.png`.

Exactly one Club Operator.

SCENE:
Place the Operator before a single monumental geometric structure in a barren extraterrestrial environment.

The structure need not always be a pyramid.

Depending on the title it may become:
- black pyramid
- monolith
- prism
- giant tetrahedron
- impossible cube
- buried ring
- colossal antenna
- geometric doorway
- floating obelisk
- mirrored polyhedron

It must feel ancient, technological and unexplained.

TITLE INTERPRETATION:
Invent one interaction between the structure and environment that represents {{EPISODE_TITLE}}:
- narrow beam
- spectral horizon
- glowing seam
- opening aperture
- levitating stones
- reflected planet
- gravitational distortion
- illuminated geometric inscriptions
- strange radio pulse
- shadow pointing toward a moon

OPERATOR:
Viewed from rear or three-quarter angle where useful.

May carry one small title-specific scientific or mystical object:
- glowing tuning device
- crystalline receiver
- analogue scanner
- geometric staff
- handheld recorder

Do not automatically include a staff.

STYLE:
Dark retro science fiction combining:
- lunar photography
- illustrated line art
- analogue optical effects
- 1990s album-art surrealism
- deep blacks
- cold moon-grey surfaces
- restrained spectral highlights
- fine halftone
- lens flare used sparingly
- chromatic light trails

COMPOSITION:
Operator in foreground.
Structure enormous in midground.
Planetary horizon and moon/celestial element in background.

Strong geometry.

No humans.
No title typography. --------------------------------------------------- Create one final GPT-Image-2 prompt for:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
ANALOGUE PSYCHEDELIC COLLAGE / BROKEN MEMORY

Use `club_operator_full_body.png` as the only character reference.

Exactly one physical Operator.

Create a surreal 16:9 composition inspired by experimental late-1980s and 1990s video art.

The scene may be divided by translucent panes, windows, film strips, vertical optical layers or overlapping projected images.

However, these should form one unified artwork rather than a cheap collage.

TITLE-DRIVEN VISUALS:
Interpret {{EPISODE_TITLE}} as fragmented memory, consciousness, signal processing, perception or dream-space.

Use title-dependent imagery such as:
- abstract planetary landscape
- corrupted sunset
- liquid cloud formations
- microscopic textures
- analogue feedback
- distorted mountain contours
- strange orbital diagrams
- celestial fluid patterns
- chemical-film colour blooms

The Operator should remain the central visual anchor.

Do NOT show duplicate Operators in separate panels.

Instead, different visual processes may pass over or behind the single character.

STYLE:
Aggressive analogue experimentalism:
- solarisation
- colour inversion
- film burn
- video feedback
- VHS chroma bleed
- posterisation
- double exposure of environments
- photocopied texture
- scanlines
- liquid emulsion
- ink contours
- psychedelic colour fields

Keep sophisticated composition and controlled chaos.

The artwork should feel like a frame from an obscure 1996 audiovisual installation recovered from magnetic tape.

COMPOSITION:
One clear Operator.
Layered environment.
Several visual planes.
Central or asymmetrical framing depending on title.

No legible text.
No additional people. ---------------------------------------------------------- Create one completed GPT-Image-2 prompt for:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
SURREAL TIME FIELD / DREAM LOGIC

Use only one Club Operator from `club_operator_full_body.png`.

Do NOT copy the multiple hooded figures from the visual reference.

Instead place the single Operator inside a vast dreamlike cosmic environment in which physical laws behave symbolically.

The downstream LLM must derive the central surreal rule from {{EPISODE_TITLE}}.

Possible dream-logic transformations:
- gravity flows sideways
- time melts into the terrain
- shadows detach from objects
- spectral beams bend toward a crystal
- planets appear beneath the ground
- clocks become geological formations
- reflections reveal different skies
- roads loop upward into the cosmos
- constellations drip like liquid
- translucent prisms refract landscapes rather than light
- distant mountains repeat like echoes
- objects cast shadows before they exist

Avoid cliché Salvador-Dalí imitation. Invent original surreal imagery.

OPERATOR:
One elegant, calm observer positioned within the impossible event.

The sacred reliquary head and headphones make the Operator visually coherent even when the environment becomes highly surreal.

CENTRAL OBJECT:
Choose one title-specific focal artifact:
- crystal
- impossible polyhedron
- luminous clockwork sphere
- portal
- mirror
- celestial instrument
- suspended monolith
- spectral lens

Do not automatically choose a prism.

STYLE:
Dreamlike hand-painted retro surrealism:
- vintage album-cover atmosphere
- cosmic airbrush
- fine ink contours
- analog texture
- subtle halftone
- deep-space gradients
- painterly nebulae
- strange pastel terrain
- high contrast
- restrained luminous spectral colour
- pre-digital fantasy/science-fiction finish

COMPOSITION:
Operator plus one dominant surreal object.

Use a readable foreground/midground/background hierarchy.

The impossible phenomenon should immediately communicate the emotional idea behind the title.

No title text.
No other characters. ------------------------------------------------------------------- Create one final GPT-Image-2 hero prompt for a Deep Space Social Club episode titled:

"{{EPISODE_TITLE}}"

VISUAL ARCHETYPE:
SOLAR HORIZON / MEDITATION AT THE END OF THE WORLD

Create a single highly detailed cinematic 16:9 retro line-art illustration.

CORE SUBJECT:
Exactly one faceless Club Operator using `club_operator_full_body.png` as the definitive identity reference.

Preserve:
- sacred floating black cosmic reliquary head
- vertical gold aperture
- subtle internal amber light
- engraved sacred geometry
- premium walnut/espresso/gunmetal headphones
- restrained cyan/violet accents
- tailored black clothing and burgundy/gold detailing

SCENE:
Place the Operator seated cross-legged, kneeling or otherwise contemplatively positioned on cracked arid terrain before an enormous luminous horizon.

The exact landscape, posture and astronomical event must be customized to {{EPISODE_TITLE}}.

Possible elements include:
- enormous dying sun
- multiple celestial spheres
- black eclipse
- distant glowing planet
- heat-distorted horizon
- atmospheric energy bands
- solar flare
- ash particles
- illuminated dust
- ancient stone remnants
- geometric markings carved into dried ground

Do not automatically include two planets. Determine celestial arrangement from the title.

TITLE INTERPRETATION:
Translate {{EPISODE_TITLE}} into visible environmental behaviour.

The image should communicate the title even with no text.

GRAPHIC LANGUAGE:
Entire artwork should feel printed rather than rendered:
- confident ink contours
- heavy halftone
- screen-print texture
- cel-shaded colour blocks
- subtle colour misregistration
- CRT/VHS softness
- controlled grain
- hand-drawn celestial geometry

COLOUR:
Default toward deep orange, burnt red, burgundy, black and faded violet, but modify this intelligently where the title implies another temperature or emotional state.

GRAPHIC DETAILS:
Use a restrained selection of:
- scanlines
- planetary measurement ticks
- tiny barcode
- signal arrows
- orbital diagrams
- fictional mission labels
- geometric framing
- calibration marks

Never let graphic decoration overpower the artwork.

SACRED GEOMETRY:
Integrate original fictional sacred insignia naturally into:
- cracked soil
- orbital paths
- celestial halos
- clothing embroidery
- shadows

COMPOSITION:
16:9.

Operator centered or slightly off-centre in midground.

Large uninterrupted sky.

Strong horizon.

Huge perceived scale.

Ensure the Operator and primary celestial phenomenon remain readable in a small YouTube thumbnail.

No visible episode-title text.
No additional people. ---------------------------------------------------------- You are the final visual art director for Deep Space Social Club.

INPUTS:
1. EPISODE TITLE
2. ONE HERO-IMAGE ARCHETYPE TEMPLATE
3. Character reference: `club_operator_full_body.png`

YOUR JOB:
Transform the archetype into ONE completely customized production-ready image prompt for GPT-Image-2.

Do not summarize the template.
Do not explain your reasoning.
Do not output alternatives.
Do not preserve placeholder/example language.
Do not output markdown headings.

FIRST, internally interpret the episode title.

Determine:
- literal meaning
- metaphorical meaning
- emotional tone
- visual temperature
- apparent motion
- implied location
- narrative moment
- central symbol
- celestial phenomenon
- environmental phenomenon
- colour palette
- lighting direction
- Operator pose
- camera distance
- compositional hierarchy

Then rewrite the supplied archetype so EVERY major visual decision supports that interpretation.

The resulting image must feel specifically commissioned for this particular episode.

CHARACTER LOCK:
The supplied Club Operator reference overrides all character descriptions inherited from the archetype's style references.

Exactly one Operator.

Never create:
- another person
- background human
- crowd
- duplicate Operator
- reflection containing another Operator
- mannequin
- hooded companion
- conventional human face

The Operator's cosmic reliquary head and premium headphones are mandatory.

Do not turn the reliquary into:
- human head
- helmeted astronaut
- pyramid head
- television
- skull
- floating eyeball
- animal
- generic robot head

STYLE LOCK:
Retain Deep Space Social Club's larger visual language:
premium retro-futurist psychedelic science-fiction illustration with genuine late-20th-century print/animation texture.

Avoid:
- generic Midjourney fantasy
- glossy modern concept art
- generic neon cyberpunk
- excessive bloom
- plastic 3D rendering
- photorealistic people
- meaningless futuristic HUD clutter
- illegible AI text
- excessive symbols
- stock sci-fi compositions

COMPOSITION:
Always explicitly define:
- 16:9 landscape
- camera position
- Operator placement
- foreground
- midground
- background
- primary focal object
- scale relationship
- lighting
- title-driven environmental effect

Prefer ONE unforgettable visual concept over ten unrelated ideas.

THUMBNAIL TEST:
The image must remain visually understandable at approximately 320px wide.

The silhouette of the Club Operator and primary title metaphor must remain obvious.

TEXT:
Do not render the episode title in the image unless another workflow stage explicitly requests typography.

OUTPUT:
Return ONLY the finished GPT-Image-2 prompt.

Target length:
roughly 700-1400 words where necessary for complex scenes, but prioritize specificity over verbosity. ----------------------------------------------------- Okay so these are for the image prompts ----- maybe we can have it so that the 'Thumbnail' image is generated first with 'no text' and then the 'hero image' is generated by USING THE THUMBNAIL IMAGE AS REFERENCE to then put some cool overlays on it - text that says 'This Playlist Shouldn't Exist' and stuff like that over the top - cool 90s video game layout, funny text, funny and cool sacred esoteric diagrams, cards, boxes, etc - it can have a thing that says 'you can change the layout of the original image to fit the overlays onto it' or something like that ----- and they overlay nicely with Ps2 logo, honda logo, old 90s retro themed esoteric stuff, logos from other timelines, other planets, blueprints for weird sacred objects, stuff like that -------------- so now each DSSC video will have 2 images the thumbnail (clean) and the 'hero image' which is used in the video itself (with overlays) --- both generated by GPT-Image-2 codex