# Diagrams

## Agentic workflow (start here)

- `agentic-workflow.excalidraw`: the editable diagram. Open it at https://excalidraw.com (Open, then pick the file) or in VS Code with the Excalidraw extension.
- `agentic-workflow.png` and `agentic-workflow.svg`: static previews of the same geometry.

It shows the six LLM agents (attacker, simulator, target, judge, coach, patcher) with model, what each perceives, decides, acts on and must never see; the
perceive/plan/act/observe/adapt loop with memory; human-in-the-loop points; guardrails; a mapping of problem statements MT-01 and TE-01 to our mechanisms
with honest status; and the run lifecycle with the numbers of run 56eb03b3.

Colour = role: red team, blue team, grey judge/verify/target, amber human, green data. Purple marks where the system ADAPTS, teal where it INVESTIGATES.

## Regenerate

WSL, from the repo root:

    python3 base/scripts/make_agentic_diagram.py
    ~/.pyenv/versions/3.11.9/bin/python base/scripts/render_diagram_png.py $PWD/docs/diagrams/agentic-workflow.svg $PWD/docs/diagrams/agentic-workflow.png

The first command writes the `.excalidraw` and `.svg`; the second renders the PNG with headless chromium (playwright). Edit the content in
`base/scripts/make_agentic_diagram.py` (text lives in the lists near the top of each section). The SVG is our own render of the same geometry, so fonts
in Excalidraw may differ slightly from the PNG.

The other `arena-*` files are older diagrams of the arena loop.
