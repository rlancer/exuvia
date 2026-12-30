import { useState } from "react";
import { useWidth } from "./useWidth";

export interface Score {
  hours_left: number;
  markets: number;
  brier: number;
  same_guess: number;
}

const HEIGHT = 220;
const PAD = { left: 44, right: 16, top: 26, bottom: 34 };

export function Sharpening({ scores }: { scores: Score[] }) {
  const [box, width] = useWidth();
  const [at, setAt] = useState<number | null>(null);
  if (!scores.length) return null;

  const line = [...scores].sort((a, b) => b.hours_left - a.hours_left);
  const from = line[0].hours_left;
  const to = line[line.length - 1].hours_left;
  const top = Math.ceil(Math.max(...line.map(s => s.brier)) * 20) / 20 || 0.05;
  const x = (h: number) => PAD.left + ((from - h) / Math.max(from - to, 1)) * (width - PAD.left - PAD.right);
  const y = (v: number) => HEIGHT - PAD.bottom - (v / top) * (HEIGHT - PAD.top - PAD.bottom);
  const over = line.find(s => s.hours_left === at);

  function point(clientX: number, svg: SVGSVGElement) {
    const px = clientX - svg.getBoundingClientRect().left;
    setAt(line.reduce((a, b) => (Math.abs(x(b.hours_left) - px) < Math.abs(x(a.hours_left) - px) ? b : a)).hours_left);
  }

  return (
    <div className="chart" ref={box}>
      {width > 0 && (
        <svg
          width={width}
          height={HEIGHT}
          role="img"
          aria-label="Brier score by hours before the close"
          onPointerMove={e => point(e.clientX, e.currentTarget)}
          onPointerLeave={() => setAt(null)}
        >
          {[0, top / 2, top].map(t => (
            <g key={t}>
              <line className="grid" x1={x(from)} x2={x(to)} y1={y(t)} y2={y(t)} />
              <text x={x(from) - 8} y={y(t) + 4} textAnchor="end">{t.toFixed(t ? 3 : 0)}</text>
            </g>
          ))}
          {line.filter(s => s.hours_left % 6 === 0).map(s => (
            <text key={s.hours_left} x={x(s.hours_left)} y={HEIGHT - 10} textAnchor="middle">{s.hours_left} h</text>
          ))}
          <text x={0} y={12}>
            {over ? `${over.hours_left} h before: ${over.brier.toFixed(3)}, over ${over.markets.toLocaleString()} markets` : "Brier score"}
          </text>
          {over && <line className="cross" x1={x(over.hours_left)} x2={x(over.hours_left)} y1={PAD.top} y2={y(0)} />}
          <polyline className="score" points={line.map(s => `${x(s.hours_left)},${y(s.brier)}`).join(" ")} />
          {over && <circle className="score-at" cx={x(over.hours_left)} cy={y(over.brier)} r={5} />}
        </svg>
      )}
    </div>
  );
}
