import { test } from 'node:test'
import { SouWen, SouWenError } from 'souwen'
import { assertSearchCase, loadSearchCases, loadParityCase } from './helpers.js'

for (const fixture of loadSearchCases()) {
  test(`Search parity: ${fixture.case}`, async () => {
    await assertSearchCase(SouWen, SouWenError, fixture)
  })
}

test('parity sample is load bearing: removing the DOI invalidates the response', async () => {
  const broken = loadParityCase()
  const body = broken.exchanges[0]!.response.body as { message: { items: Record<string, unknown>[] } }
  delete body.message.items[0]!.DOI
  delete broken.expected
  broken.expectedError = 'invalid_upstream_response'
  await assertSearchCase(SouWen, SouWenError, broken)
})
