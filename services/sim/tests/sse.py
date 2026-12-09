"""Reading a server-sent event stream in tests. httpx2 2.18 caps Response.iter_lines() at 1 MiB per line, and a
whole-world run's `personas` event is a single line of several MB, so tests split the text themselves."""


def lines(response):
    """The response's lines, however long, without their line breaks."""
    rest = ''
    for chunk in response.iter_text():
        rest += chunk
        *done, rest = rest.split('\n')
        yield from (line.rstrip('\r') for line in done)
    if rest:
        yield rest.rstrip('\r')
