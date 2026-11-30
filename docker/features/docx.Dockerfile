# claude-feat: docx
# claude-feat-requires: docs
# claude-feat-md: Word documents: the docx npm package (require('docx') from any directory), LibreOffice Writer headless (soffice, to render a .docx to PDF or convert a .doc), Python lxml and defusedxml. pandoc reads a .docx, pdftoppm turns its PDF into pictures

# What the docx skill works with: pandoc and pdftoppm of the docs feature,
# hence the requirement above, and what follows.

# LibreOffice Writer, the build without the GUI, for the sandbox has no
# display. With metric-compatible stand-ins for the fonts Word documents
# name most (Carlito for Calibri, Caladea for Cambria, Liberation for Arial,
# Times New Roman and Courier New), so a rendered page breaks where it
# would in Word.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
    libreoffice-writer-nogui \
    fonts-crosextra-carlito \
    fonts-crosextra-caladea \
    fonts-liberation2 \
    fonts-dejavu-core \
    fontconfig \
    && rm -rf /var/lib/apt/lists/* \
    && fc-cache -f

# lxml and defusedxml, named in docx/requirements.in and locked by hash in
# docx/requirements.txt
COPY docx/requirements.txt /tmp/docx-requirements.txt
RUN uv pip install --system --break-system-packages --no-cache \
    --require-hashes -r /tmp/docx-requirements.txt \
    && rm /tmp/docx-requirements.txt

# The docx package, named in docx/package.json and locked with what it needs
# in docx/package-lock.json, by version and checksum, installed without the
# scripts of the packages. Node looks in NODE_PATH last, so a script
# anywhere can require it, and a project's own docx in its node_modules
# still comes first.
COPY docx/package.json docx/package-lock.json /opt/docx/
RUN cd /opt/docx \
    && npm ci --ignore-scripts --omit=dev --no-audit --no-fund \
    && npm cache clean --force
ENV NODE_PATH=/opt/docx/node_modules
