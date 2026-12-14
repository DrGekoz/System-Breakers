Create a directory for Deep Space Social Club hero-image prompt templates.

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

The downstream LLM's OUTPUT must contain ONLY the completed image-generation prompt. -----------------------------------
