const SITE = "https://exuvia.run";

export default {
  fetch(request) {
    const { pathname, search } = new URL(request.url);
    const location = SITE + pathname + search;
    // The body is for a client that does not follow redirects, such as an
    // agent that runs plain `curl` on an old setup prompt.
    return new Response(`Moved to ${location}\n`, {
      status: 301,
      headers: { Location: location, "Content-Type": "text/plain; charset=utf-8" },
    });
  },
};
