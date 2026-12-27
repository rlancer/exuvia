const INK = "#2b0b22";
const line = { stroke: INK, strokeWidth: 7, strokeLinecap: "round", strokeLinejoin: "round" } as const;

/** The pig, at work. It has been at it for some time. */
export function PigAtTerminal() {
  return (
    <svg className="pig" viewBox="0 0 720 520" role="img" aria-label="A pink pig with half-closed eyes, typing at an old computer terminal">
      {/* the tail, behind everything */}
      <path className="tail" d="M632 330c34 4 44-26 24-36-18-8-32 14-14 26 20 14 48 0 50-26" fill="none" {...line} strokeWidth={9} />
      {/* body */}
      <path d="M396 452c-8-120 34-196 124-196 86 0 132 72 128 196z" fill="#ff8fbb" {...line} />
      <path d="M452 452c0-66 26-104 66-104s64 38 64 104z" fill="#ffc0d8" />
      {/* ears */}
      <path d="M392 106c-14-44-8-74 6-80 20-8 58 22 70 56z" fill="#f4699f" {...line} />
      <path d="M514 80c18-36 56-60 74-50 16 10 6 52-20 86z" fill="#f4699f" {...line} />
      {/* head */}
      <path d="M362 186c0-74 52-118 122-118s122 46 122 120-52 114-124 114-120-42-120-116z" fill="#ff9fc5" {...line} />
      {/* cheeks */}
      <ellipse cx="560" cy="222" rx="22" ry="14" fill="#f4699f" opacity=".55" />
      <ellipse cx="392" cy="232" rx="15" ry="12" fill="#f4699f" opacity=".55" />
      {/* eyes, half closed */}
      <g className="eyes">
        <circle cx="418" cy="160" r="21" fill="#fff" {...line} strokeWidth={6} />
        <circle cx="514" cy="160" r="21" fill="#fff" {...line} strokeWidth={6} />
        <circle cx="410" cy="167" r="8" fill={INK} />
        <circle cx="506" cy="167" r="8" fill={INK} />
        <path d="M397 158a21 21 0 0 1 42 0zM493 158a21 21 0 0 1 42 0z" fill="#ff8fbb" {...line} strokeWidth={6} />
      </g>
      {/* snout */}
      <ellipse cx="458" cy="222" rx="52" ry="37" fill="#f4699f" {...line} />
      <ellipse cx="440" cy="221" rx="8" ry="13" fill={INK} />
      <ellipse cx="476" cy="221" rx="8" ry="13" fill={INK} />
      <path d="M432 276c16 6 34 6 50 0" fill="none" {...line} strokeWidth={6} />
      {/* the terminal */}
      <path d="M58 116q0-22 22-22h236q22 0 22 22v220q0 22-22 22H80q-22 0-22-22z" fill="#fff" {...line} />
      <path d="M86 138q0-14 14-14h196q14 0 14 14v156q0 14-14 14H100q-14 0-14-14z" fill={INK} />
      <g className="screen" fill="#c6ff4a">
        <rect x="106" y="146" width="12" height="10" />
        <rect className="t1" x="126" y="146" width="104" height="10" />
        <rect x="106" y="172" width="12" height="10" />
        <rect className="t2" x="126" y="172" width="148" height="10" />
        <rect x="106" y="198" width="12" height="10" />
        <rect className="t3" x="126" y="198" width="76" height="10" />
        <rect x="106" y="224" width="12" height="10" />
        <rect className="t4" x="126" y="224" width="128" height="10" />
        <rect x="106" y="250" width="12" height="10" />
        <rect className="cursor" x="126" y="246" width="14" height="18" />
      </g>
      <circle cx="300" cy="333" r="7" fill="#c6ff4a" stroke={INK} strokeWidth="5" />
      <path d="M96 333h64" {...line} strokeWidth={6} />
      <path d="M150 358h96l14 50H136z" fill="#ffc0d8" {...line} />
      {/* desk */}
      <path d="M24 452h672" {...line} strokeWidth={10} />
      <path d="M92 408h212q12 0 14 12l4 32H74l4-32q2-12 14-12z" fill="#fff" {...line} />
      <path d="M104 430h190" {...line} strokeWidth={6} strokeDasharray="1 16" />
      {/* trotters */}
      <g className="left hand">
        <path d="M424 344c-40 10-82 32-112 62" fill="none" stroke={INK} strokeWidth="50" strokeLinecap="round" />
        <path d="M424 344c-40 10-82 32-112 62" fill="none" stroke="#ff8fbb" strokeWidth="36" strokeLinecap="round" />
        <path d="M322 380l18 22-32 28-24-4 2-22z" fill="#8c2f5c" {...line} strokeWidth={6} />
      </g>
      <g className="right hand">
        <path d="M466 372c-48 4-86 20-112 46" fill="none" stroke={INK} strokeWidth="50" strokeLinecap="round" />
        <path d="M466 372c-48 4-86 20-112 46" fill="none" stroke="#ff9fc5" strokeWidth="36" strokeLinecap="round" />
        <path d="M362 394l18 24-28 26-28-2 2-22z" fill="#8c2f5c" {...line} strokeWidth={6} />
      </g>
    </svg>
  );
}

/** The snout alone: the mark of the Slopdex. */
export function Snout() {
  return (
    <svg viewBox="0 0 40 32" width="34" height="27" aria-hidden="true">
      <ellipse cx="20" cy="16" rx="17.5" ry="13.5" fill="#f4699f" stroke={INK} strokeWidth="3.4" />
      <ellipse cx="14" cy="16" rx="2.8" ry="4.6" fill={INK} />
      <ellipse cx="26" cy="16" rx="2.8" ry="4.6" fill={INK} />
    </svg>
  );
}
