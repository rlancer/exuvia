import { useState } from "react";
import { IN_WORKBENCH } from "./Exuvia";
import { picks } from "./picks";

/** The film of the awards on YouTube, made in video/help/the-sloppies. */
const VIDEO = { id: "M7tXsPR8M_s", length: "7:32" };

/** Our own picture, with a play button. Nothing is asked of YouTube before somebody presses it. The workbench lets no page in a page, so there it opens YouTube. */
export function Ceremony() {
  const [on, setOn] = useState(false);
  const title = `The Sloppies ${picks.year}: the ceremony`;
  return (
    <section className="ceremony" id="ceremony">
      <div className="words">
        <h2>Watch the ceremony</h2>
        <p>Two hosts in black tie, a merge conflict in the envelope and a countdown to midnight. It gives away the winners below.</p>
      </div>
      <div className="player">
        {on ? (
          <iframe
            src={`https://www.youtube-nocookie.com/embed/${VIDEO.id}?autoplay=1&rel=0`}
            title={title}
            allow="autoplay; encrypted-media; fullscreen; picture-in-picture"
            referrerPolicy="strict-origin-when-cross-origin"
            allowFullScreen
          />
        ) : (
          <a
            href={`https://www.youtube.com/watch?v=${VIDEO.id}`}
            target="_blank"
            rel="noreferrer"
            aria-label={`Play the video: ${title}, ${VIDEO.length}`}
            onClick={(e) => {
              if (IN_WORKBENCH || e.ctrlKey || e.metaKey || e.shiftKey) return;
              e.preventDefault();
              setOn(true);
            }}
          >
            <span className="play">
              <svg viewBox="0 0 24 24" width="34" height="34" aria-hidden="true">
                <path d="M7 4l13 8-13 8z" fill="currentColor" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
              </svg>
            </span>
            <span className="length">{VIDEO.length}</span>
          </a>
        )}
      </div>
    </section>
  );
}
