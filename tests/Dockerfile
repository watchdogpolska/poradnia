FROM cypress/included:16.5.1

RUN apt-get update && apt-get install -y --no-install-recommends wait-for-it \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /e2e
# Dependencies first, so editing a spec does not reinstall them. There is
# no package-lock.json here, so "npm ci" after "npm install" only installed
# everything a second time.
COPY package.json ./
RUN npm install
COPY . .

RUN cypress verify

# Use cypres immage entrypoint to run tests
