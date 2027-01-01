FROM cypress/included:16.6.0

WORKDIR /e2e
# Dependencies first, so editing a spec does not reinstall them. There is
# no package-lock.json here, so "npm ci" after "npm install" only installed
# everything a second time.
COPY package.json ./
RUN npm install
COPY . .

RUN cypress verify

# Use cypres immage entrypoint to run tests
