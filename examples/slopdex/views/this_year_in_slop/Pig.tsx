const INK = "#2b0b22";
const line = { stroke: INK, strokeWidth: 7, strokeLinecap: "round", strokeLinejoin: "round" } as const;

/** The pig, at work. It has been at it for some time. Asleep, the terminal carries on without it. */
export function PigAtTerminal({ asleep = false }: { asleep?: boolean }) {
  return (
    <svg className={asleep ? "pig asleep" : "pig"} viewBox="0 0 720 520" role="img" aria-label={asleep ? "The pig asleep at its desk, while the terminal goes on typing" : "A pink pig with half-closed eyes, typing at an old computer terminal"}>
      {/* the tail, behind everything */}
      <path className="tail" d="M632 330c34 4 44-26 24-36-18-8-32 14-14 26 20 14 48 0 50-26" fill="none" {...line} strokeWidth={9} />
      {/* body */}
      <path d="M396 452c-8-120 34-196 124-196 86 0 132 72 128 196z" fill="#ff8fbb" {...line} />
      <path d="M452 452c0-66 26-104 66-104s64 38 64 104z" fill="#ffc0d8" />
      <g className="head">
        {/* ears */}
        <path d="M392 106c-14-44-8-74 6-80 20-8 58 22 70 56z" fill="#f4699f" {...line} />
        <path d="M514 80c18-36 56-60 74-50 16 10 6 52-20 86z" fill="#f4699f" {...line} />
        {/* head */}
        <path d="M362 186c0-74 52-118 122-118s122 46 122 120-52 114-124 114-120-42-120-116z" fill="#ff9fc5" {...line} />
        {/* cheeks */}
        <ellipse cx="560" cy="222" rx="22" ry="14" fill="#f4699f" opacity=".55" />
        <ellipse cx="392" cy="232" rx="15" ry="12" fill="#f4699f" opacity=".55" />
        {/* eyes, half closed */}
        {asleep ? (
          <path d="M396 166q22 18 44 0M492 166q22 18 44 0" fill="none" {...line} />
        ) : (
          <g className="eyes">
            <circle cx="418" cy="160" r="21" fill="#fff" {...line} strokeWidth={6} />
            <circle cx="514" cy="160" r="21" fill="#fff" {...line} strokeWidth={6} />
            <circle cx="410" cy="167" r="8" fill={INK} />
            <circle cx="506" cy="167" r="8" fill={INK} />
            <path d="M397 158a21 21 0 0 1 42 0zM493 158a21 21 0 0 1 42 0z" fill="#ff8fbb" {...line} strokeWidth={6} />
          </g>
        )}
        {/* snout */}
        <ellipse cx="458" cy="222" rx="52" ry="37" fill="#f4699f" {...line} />
        <ellipse cx="440" cy="221" rx="8" ry="13" fill={INK} />
        <ellipse cx="476" cy="221" rx="8" ry="13" fill={INK} />
        <path d="M432 276c16 6 34 6 50 0" fill="none" {...line} strokeWidth={6} />
      </g>
      {asleep && (
        <g className="snores" fill={INK} fontFamily="Bowlby, Arial Black, sans-serif">
          <text x="600" y="150" fontSize="34">z</text>
          <text x="632" y="104" fontSize="46">z</text>
          <text x="672" y="48" fontSize="62">z</text>
        </g>
      )}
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

/** What poses as one: a wolf, with a snout on a string. */
export function Impostor() {
  return (
    <svg className="impostor" viewBox="0 0 420 400" role="img" aria-label="A grey wolf looking sideways, wearing a false pig snout held on with string">
      <path d="M96 168L74 26q-2-14 11-7l84 62zM324 168l22-142q2-14-11-7l-84 62z" fill="#8d83a3" {...line} />
      <path d="M106 128L96 58l44 34zM314 128l10-70-44 34z" fill={INK} />
      <path d="M210 74c78 0 122 44 126 104l36 34-34 10 18 40-42-4c-22 48-56 92-104 92s-82-44-104-92l-42 4 18-40-34-10 36-34c4-60 48-104 126-104z" fill="#a89ebd" {...line} />
      <path d="M210 176c40 0 70 30 70 72s-28 86-70 86-70-44-70-86 30-72 70-72z" fill="#f3eff8" {...line} strokeWidth={6} />
      <circle cx="154" cy="164" r="20" fill="#fff" {...line} strokeWidth={6} />
      <circle cx="266" cy="164" r="20" fill="#fff" {...line} strokeWidth={6} />
      <circle cx="164" cy="166" r="8" fill={INK} />
      <circle cx="276" cy="166" r="8" fill={INK} />
      <path d="M126 134l44 8M294 134l-44 8" fill="none" {...line} strokeWidth={9} />
      <path d="M84 206q60 16 82 28M336 206q-60 16-82 28" fill="none" {...line} strokeWidth={4} />
      <path d="M164 300q46 30 92 0l-10 22-14-10-12 18-12-18-14 16-10-18z" fill="#fff" {...line} strokeWidth={5} />
      <ellipse cx="210" cy="244" rx="50" ry="36" fill="#f4699f" {...line} />
      <ellipse cx="193" cy="243" rx="7" ry="12" fill={INK} />
      <ellipse cx="227" cy="243" rx="7" ry="12" fill={INK} />
    </svg>
  );
}

/** The Sloppy: the pig in gold, holding up its terminal. */
export function Trophy() {
  const shade = "#e0a100";
  return (
    <svg className="pig trophy" viewBox="0 0 560 600" role="img" aria-label="A golden trophy of a pig with half-closed eyes, holding a small computer terminal over its head">
      {/* arms, up */}
      <path d="M190 366C120 330 112 232 150 150M370 366c70-36 78-134 40-216" fill="none" stroke={INK} strokeWidth="50" strokeLinecap="round" />
      <path d="M190 366C120 330 112 232 150 150M370 366c70-36 78-134 40-216" fill="none" stroke="#ffc933" strokeWidth="36" strokeLinecap="round" />
      {/* body */}
      <path d="M172 484c-8-104 26-168 108-168s116 64 108 168z" fill="#ffc933" {...line} />
      <path d="M226 484c0-60 20-92 54-92s54 32 54 92z" fill="#ffe08a" />
      {/* the terminal */}
      <path d="M142 40q0-18 18-18h240q18 0 18 18v94q0 18-18 18H160q-18 0-18-18z" fill="#fff3c9" {...line} />
      <path d="M166 58q0-12 12-12h204q12 0 12 12v58q0 12-12 12H178q-12 0-12-12z" fill={INK} />
      <g className="screen" fill="#c6ff4a">
        <rect x="184" y="64" width="12" height="10" />
        <rect className="t1" x="204" y="64" width="128" height="10" />
        <rect x="184" y="92" width="12" height="10" />
        <rect className="cursor" x="204" y="88" width="14" height="18" />
      </g>
      <path d="M130 128l34-6 12 28-20 18-28-10zM430 128l-34-6-12 28 20 18 28-10z" fill={shade} {...line} strokeWidth={6} />
      {/* head */}
      <path d="M200 228c-22-34-22-62-10-66 18-6 48 14 60 40zM360 228c22-34 22-62 10-66-18-6-48 14-60 40z" fill={shade} {...line} />
      <path d="M172 284c0-62 44-98 108-98s108 36 108 98-46 96-108 96-108-34-108-96z" fill="#ffd454" {...line} />
      <circle cx="236" cy="258" r="19" fill="#fff" {...line} strokeWidth={6} />
      <circle cx="324" cy="258" r="19" fill="#fff" {...line} strokeWidth={6} />
      <circle cx="236" cy="265" r="7" fill={INK} />
      <circle cx="324" cy="265" r="7" fill={INK} />
      <path d="M217 256a19 19 0 0 1 38 0zM305 256a19 19 0 0 1 38 0z" fill={shade} {...line} strokeWidth={6} />
      <ellipse cx="280" cy="308" rx="46" ry="32" fill={shade} {...line} />
      <ellipse cx="264" cy="307" rx="7" ry="11" fill={INK} />
      <ellipse cx="296" cy="307" rx="7" ry="11" fill={INK} />
      <path d="M258 354c14 6 30 6 44 0" fill="none" {...line} strokeWidth={6} />
      {/* plinth */}
      <path d="M146 484h268l18 36H128z" fill={shade} {...line} />
      <path d="M112 520h336v66H112z" fill={INK} {...line} />
      <text x="280" y="566" textAnchor="middle" fontFamily="Bowlby, Arial Black, sans-serif" fontSize="34" fill="#c6ff4a">
        SLOPPY
      </text>
    </svg>
  );
}
