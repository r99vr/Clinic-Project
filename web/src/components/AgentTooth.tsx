/**
 * Each agent is one tooth of a quadrant, counted from the middle: seven teeth, seven agents.
 * Reception is the front tooth, the one everybody sees first.
 */
const SHAPES: Record<string, string> = {
  // central incisor
  reception:
    "M10 4h20c2.6 0 3.7 2 3.4 4.6l-1.5 11.8c-.5 3.7-2 5.7-2.8 9.2C27.6 36 24 45 20 45s-7.6-9-9.1-15.4c-.8-3.5-2.3-5.5-2.8-9.2L6.6 8.6C6.3 6 7.4 4 10 4z",
  // lateral incisor
  reminder:
    "M13 5h13c3.6 0 5 2 4.7 5l-1.2 10.5c-.4 3.5-1.6 5.5-2.3 9C26 36 23.3 45 20 45s-6-9-7.2-15.5c-.7-3.5-1.9-5.5-2.3-9L9.3 10C9 7 10 5 13 5z",
  // canine
  waitlist:
    "M20 2.5c3.2 3.6 10.4 5.3 11 10.5.4 4-1.9 8-2.9 12C26.5 31.5 23.6 46 20 46s-6.5-14.5-8.1-21c-1-4-3.3-8-2.9-12 .6-5.2 7.8-6.9 11-10.5z",
  // first premolar
  payment:
    "M13.5 4c3 0 4.3 2.6 6.5 2.6S23.5 4 26.5 4c4.3 0 6.3 3.8 5.9 8-.4 4.3-2.3 7.6-2.9 12-.8 6-1.6 20-4.7 20-2.6 0-2.6-7.5-4.8-7.5s-2.2 7.5-4.8 7.5c-3.1 0-3.9-14-4.7-20-.6-4.4-2.5-7.7-2.9-12C7.2 7.8 9.2 4 13.5 4z",
  // second premolar
  reviews:
    "M13.5 4.5c3 0 4.5 2 6.5 2s3.5-2 6.5-2c4.3 0 6.3 3.6 5.9 7.5-.4 4.3-2 7.6-2.8 12C28.4 31 24.5 45 20 45s-8.4-14-9.6-21c-.8-4.4-2.4-7.7-2.8-12-.4-3.9 1.6-7.5 5.9-7.5z",
  // first molar
  recall:
    "M9.5 5c2.7 0 3.5 1.8 5.3 1.8S17.4 5 20 5s3.4 1.8 5.2 1.8S27.8 5 30.5 5c4.5 0 6.2 3.8 5.7 8-.5 4.5-2.7 7.5-3.2 12-.7 6.5-.9 19-4.4 19-3.7 0-3.6-13.5-8.6-13.5S15.1 44 11.4 44C7.9 44 7.7 31.5 7 25c-.5-4.5-2.7-7.5-3.2-12C3.3 8.8 5 5 9.5 5z",
  // second molar
  plan_followup:
    "M11 5.5c3.8 0 5 2 9 2s5.2-2 9-2c4.6 0 6.3 3.6 5.9 7.7-.5 4.4-2.9 7.3-3.7 11.8C30 31.8 28.6 43 25.4 43c-2.8 0-2.2-9.5-5.4-9.5S17.4 43 14.6 43C11.4 43 10 31.8 8.8 25c-.8-4.5-3.2-7.4-3.7-11.8C4.7 9.1 6.4 5.5 11 5.5z",
};

/** What the agent does, drawn on the crown where a brace bracket would sit. 16 x 16. */
const GLYPHS: Record<string, string> = {
  reception: "M2.5 3.5h11v7.5H8l-3 2.5V11H2.5z",
  reminder: "M8 2.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11zM8 5v3.2l2.2 1.5",
  waitlist: "M3 4.5h10M3 8h7M3 11.5h4.5",
  payment: "M2.5 4h11v8h-11zM2.5 7h11",
  reviews: "M8 2.3l1.7 3.6 3.9.5-2.9 2.7.8 3.9L8 11.1 4.5 13l.8-3.9L2.4 6.4l3.9-.5z",
  recall: "M12.8 5.5A5.3 5.3 0 1 0 13.3 9M13.3 2.6v3.2h-3.2",
  plan_followup: "M2.8 8.3l3.4 3.4 7-7.2",
};

export default function AgentTooth({
  agent,
  fill,
  glyph,
  dashed = false,
  className = "",
}: {
  agent: string;
  fill: string;
  glyph: string;
  dashed?: boolean;
  className?: string;
}) {
  return (
    <svg viewBox="0 0 40 48" className={className} aria-hidden>
      <path
        d={SHAPES[agent] ?? SHAPES.reviews}
        style={{ fill, transition: "fill 400ms" }}
        {...(dashed && { stroke: glyph, strokeWidth: 1.5, strokeDasharray: "3 3" })}
      />
      <path
        d={GLYPHS[agent] ?? "M4 8h8"}
        transform="translate(12 8.5)"
        fill="none"
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeLinejoin="round"
        style={{ stroke: glyph, transition: "stroke 400ms" }}
      />
    </svg>
  );
}
