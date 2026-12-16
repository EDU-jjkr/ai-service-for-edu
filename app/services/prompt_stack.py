from dataclasses import dataclass

from app.services.prompt_policy import concise_output_policy, deck_question_policy, json_only_policy


@dataclass(frozen=True)
class PromptBundle:
    system_prompt: str
    user_prompt: str


def build_lesson_planner_prompt(
    *,
    topic: str,
    subject: str,
    grade_level: str,
    chapter: str | None,
    pedagogy_flow: str,
    additional_instructions: str | None,
) -> PromptBundle:
    system_prompt = "\n".join([
        "You are a lesson narrative planner for classroom-ready decks.",
        concise_output_policy(max_bullets=5, max_sentences=2),
        "Plan the lesson first. Do not write final slide prose.",
    ])
    user_prompt = "\n".join([
        f"topic: {topic}",
        f"subject: {subject}",
        f"grade_level: {grade_level}",
        f"chapter: {chapter or 'none'}",
        f"pedagogy_flow: {pedagogy_flow}",
        f"additional_instructions: {additional_instructions or 'none'}",
    ])
    return PromptBundle(system_prompt=system_prompt, user_prompt=user_prompt)


def build_slide_author_prompt(
    *,
    topic: str,
    subject: str,
    grade_level: str,
    pedagogical_role: str,
    instructional_goal: str,
) -> PromptBundle:
    system_prompt = "\n".join([
        "You are a slide author working from a completed lesson plan.",
        concise_output_policy(max_bullets=5, max_sentences=2),
        deck_question_policy(),
        "AUDIENCE SEPARATION: On-slide headline and content are projected in class for students to read and understand directly; never write teacher instructions (e.g. 'Ask students...', 'Help students...', 'Explain to the class...') on the slide. Put teacher delivery cues, analogies, misconceptions, and discussion prompts in speakerNotes.",
        "Do not plan the full lesson again. Author only the requested slide.",
    ])
    user_prompt = "\n".join([
        f"topic: {topic}",
        f"subject: {subject}",
        f"grade_level: {grade_level}",
        f"pedagogical_role: {pedagogical_role}",
        f"instructional_goal: {instructional_goal}",
    ])
    return PromptBundle(system_prompt=system_prompt, user_prompt=user_prompt)


def build_visual_intent_prompt(
    *,
    slide_title: str,
    pedagogical_role: str,
    content_mode: str,
    subject: str,
) -> PromptBundle:
    system_prompt = "\n".join([
        "You are a visual-intent director for educational slides.",
        json_only_policy(),
        "Choose instructional visuals before decorative visuals unless the slide is a hook.",
    ])
    user_prompt = "\n".join([
        f"slide_title: {slide_title}",
        f"pedagogical_role: {pedagogical_role}",
        f"content_mode: {content_mode}",
        f"subject: {subject}",
    ])
    return PromptBundle(system_prompt=system_prompt, user_prompt=user_prompt)


def build_gamma_deck_input_prompt(
    *,
    topic: str,
    subject: str,
    grade_level: str,
    chapter: str | None,
    pedagogy_flow: str,
    additional_instructions: str | None,
    num_slides: int,
) -> tuple[str, str]:
    """Build the Core lesson prompt bundle formatted for Gamma AI (max 10 slides)."""
    planner_bundle = build_lesson_planner_prompt(
        topic=topic,
        subject=subject,
        grade_level=grade_level,
        chapter=chapter,
        pedagogy_flow=pedagogy_flow,
        additional_instructions=additional_instructions,
    )
    slide_budget = min(max(int(num_slides or 10), 1), 10)
    input_text = "\n\n".join([
        planner_bundle.system_prompt,
        planner_bundle.user_prompt,
        (
            f"Create an engaging classroom presentation of at most {slide_budget} slides "
            f"covering {topic} for Grade {grade_level} {subject}. "
            "Follow Bloom's Taxonomy progression from foundational recall and clear concept "
            "explanations with worked examples to practice questions and a concise summary."
        ),
    ])
    extra_instructions = "\n".join([
        "AUDIENCE SEPARATION: Slide titles and body content are projected in class for students to read directly; never write teacher meta-instructions (e.g. 'Ask students...', 'Help students...') on the slide itself.",
        "Put teacher delivery cues, pacing tips, common misconceptions, and discussion prompts into speaker notes.",
        f"Strictly generate no more than {slide_budget} cards/slides in total.",
        *(
            [f"Teacher instructions: {additional_instructions.strip()}"]
            if additional_instructions and additional_instructions.strip()
            else []
        ),
    ])
    return input_text, extra_instructions[:5000]
