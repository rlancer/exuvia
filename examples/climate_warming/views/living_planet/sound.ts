/** The record as sound: a low chord that opens as the planet warms, and a note for every year that passes. */
const SCALE = [0, 3, 5, 7, 10];

export class Sound {
  private ctx = new AudioContext();
  private master = this.ctx.createGain();
  private filter = this.ctx.createBiquadFilter();
  private echo = this.ctx.createDelay(1);
  private lastNote = 0;

  constructor() {
    const { ctx, master, filter, echo } = this;
    master.gain.value = 0;
    const soft = ctx.createDynamicsCompressor();
    master.connect(soft).connect(ctx.destination);
    filter.type = "lowpass";
    filter.frequency.value = 160;
    filter.Q.value = 3;
    const bed = ctx.createGain();
    bed.gain.value = 0.11;
    filter.connect(bed).connect(master);
    for (const [hz, detune] of [
      [55, -5],
      [55, 6],
      [82.4, 3],
      [110, -4],
    ]) {
      const o = ctx.createOscillator();
      o.type = "sawtooth";
      o.frequency.value = hz;
      o.detune.value = detune;
      o.connect(filter);
      o.start();
    }
    echo.delayTime.value = 0.31;
    const again = ctx.createGain();
    again.gain.value = 0.42;
    echo.connect(again).connect(echo);
    echo.connect(master);
    void ctx.resume();
    master.gain.linearRampToValueAtTime(0.8, ctx.currentTime + 1.5);
  }

  /** The planet's mean now, in degrees above 1850-1900. */
  warmth(c: number): void {
    this.filter.frequency.setTargetAtTime(150 * Math.pow(2, Math.max(-0.4, c) * 2.6), this.ctx.currentTime, 0.25);
  }

  /** One year: warmer is higher. */
  note(c: number): void {
    const { ctx } = this;
    const t = ctx.currentTime;
    if (t - this.lastNote < 0.045) return;
    this.lastNote = t;
    const step = Math.max(0, Math.round((c + 0.4) * 9));
    const semis = 12 * Math.floor(step / SCALE.length) + SCALE[step % SCALE.length];
    const o = ctx.createOscillator();
    const g = ctx.createGain();
    o.type = "triangle";
    o.frequency.value = 220 * Math.pow(2, semis / 12);
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(0.13, t + 0.008);
    g.gain.exponentialRampToValueAtTime(0.0005, t + 0.7);
    o.connect(g);
    g.connect(this.master);
    g.connect(this.echo);
    o.start(t);
    o.stop(t + 0.75);
  }

  close(): void {
    this.master.gain.setTargetAtTime(0, this.ctx.currentTime, 0.15);
    setTimeout(() => void this.ctx.close(), 700);
  }
}
