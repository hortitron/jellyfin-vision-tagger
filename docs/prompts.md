# Own prompts

Every text the model gets is a template. In the admin page open **Prompts**.

| Template | When it is used |
|---|---|
| One pass | frames to description, presets `fast` and `normal` |
| Notes | first of two passes: what is in every frame |
| Story | second of two passes: notes to description |
| Series | description of a whole series from its episodes |
| Kinds | a few sentences for each kind of video, they replace `{{kind_guide}}` |

The standard set cannot be changed. Change a text, enter a name and press **Save as a new set**. Your sets are in the list at the top of the page: **Use** makes a set the standard choice, **Edit** opens it, **Delete** removes it for good. A single job can use another set. A set needs only the texts you changed, the rest comes from the standard one.

**Try on one video** uses the text from the editor, also when it is not saved, and shows the result. The files are written only after you press **Write this result**.

## Placeholders

| Placeholder | Value |
|---|---|
| `{{file_name}}`, `{{folders}}` | cleaned names |
| `{{duration}}`, `{{recorded_on}}` | from the file |
| `{{frame_count}}`, `{{frame_times}}` | number and position of the frames |
| `{{episode_context}}` | series, number, plot of the previous episode |
| `{{source_info}}` | title and description of the page, for downloaded videos |
| `{{outside_info}}` | text from Wikipedia or TMDb, if the search is on |
| `{{transcript}}` | words said around the frames, with the time, if speech is on |
| `{{observations}}` | notes of the first pass, only in Story |
| `{{language}}`, `{{kind_guide}}` | language of the result, instructions for the kind |

An unknown fact is an empty text or "unknown".

## Numbers of the frames

The model gets every frame with a white strip above it: "Frame 0", "Frame 1" and so on. The pictures next to your video have no strip. Keep this rule in your own version of "One pass" and "Notes", otherwise the model may describe the strip:

```
- The number of a frame is written in the white strip above it. Always use exactly this number. The strip is not part of the video: never mention it.
```

## The answer

The model must return JSON with the fields `title`, `tagline`, `plot`, `genres`, `tags`, and in passes with frames also `best_frames`. Ollama enforces this form, so a prompt may change the content of the fields, but not their names.

## Examples

**Sports club.** Kind "event":

```
This is a training session or a match of a local volleyball club. Name the exercise or the phase of the game. Read numbers on the shirts and the score on the board. Do not guess who wins if the end is not in the frames.
```

**Workshop.** Kind "general":

```
This video shows work in a home workshop. Say what is being made or repaired, from which material and with which tools, step by step. Put the tools and the materials into the tags.
```

**Shorter descriptions.** In "One pass" replace the sentence about `plot`:

```
- "plot": 2-3 sentences. Say only what is needed to find this video again.
```

## What helps

- Say what to do, not only what to avoid.
- Give the facts you know: a folder "2019 Carpathians" helps more than a long prompt.
- Change one thing at a time and try it on the same video.
- With a small model use two passes and short instructions.
