import { useWidth } from "./useWidth";

export interface Group {
  hours_left: number;
  from_price: number;
  to_price: number;
  markets: number;
  events: number;
  avg_price: number;
  happened: number;
  low: number;
  high: number;
}

interface Props {
  groups: Group[];
  picked: number;
  onPick: (from: number) => void;
  few: number;
  percent: (v: number) => string;
}

const TICKS = [0, 0.25, 0.5, 0.75, 1];
const HEIGHT = 380;
const PAD = { left: 44, right: 16, top: 26, bottom: 42 };

export function Calibration({ groups, picked, onPick, few, percent }: Props) {
  const [box, width] = useWidth();
  const x = (v: number) => PAD.left + v * (width - PAD.left - PAD.right);
  const y = (v: number) => HEIGHT - PAD.bottom - v * (HEIGHT - PAD.top - PAD.bottom);

  return (
    <div className="chart" ref={box}>
      {width > 0 && (
        <svg width={width} height={HEIGHT} role="group" aria-label="Price against how often it came true">
          {TICKS.map(t => (
            <g key={t}>
              <line className="grid" x1={x(0)} x2={x(1)} y1={y(t)} y2={y(t)} />
              <text x={x(0) - 8} y={y(t) + 4} textAnchor="end">{t * 100}%</text>
              <text x={x(t)} y={HEIGHT - PAD.bottom + 18} textAnchor="middle">{t * 100}¢</text>
            </g>
          ))}
          <text x={0} y={12}>How often it happened</text>
          <text x={x(1)} y={HEIGHT - 4} textAnchor="end">Price of yes</text>
          <line className="perfect" x1={x(0)} y1={y(0)} x2={x(1)} y2={y(1)} />
          {groups.map(g => {
            const label = `Price ${percent(g.avg_price)}, happened ${percent(g.happened)}, ${g.events} events`;
            return (
              <g
                key={g.from_price}
                className={"point" + (g.events < few ? " few" : "") + (g.from_price === picked ? " picked" : "")}
                role="button"
                tabIndex={0}
                aria-label={label}
                aria-pressed={g.from_price === picked}
                onPointerEnter={() => onPick(g.from_price)}
                onFocus={() => onPick(g.from_price)}
                onClick={() => onPick(g.from_price)}
              >
                <line x1={x(g.avg_price)} x2={x(g.avg_price)} y1={y(g.low)} y2={y(g.high)} />
                <circle cx={x(g.avg_price)} cy={y(g.happened)} r={g.from_price === picked ? 8 : 5.5} />
                <rect x={x(g.avg_price) - 12} width={24} y={PAD.top} height={HEIGHT - PAD.top - PAD.bottom} />
              </g>
            );
          })}
        </svg>
      )}
    </div>
  );
}
