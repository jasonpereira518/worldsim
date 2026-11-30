import { connection } from 'next/server';
import { proxy } from '@/lib/simProxy';

/** Places a run can be limited to (countries, regions, states); none when only the mock engine is available. */
export async function GET() {
  await connection();
  return (await proxy('/scopes')) ?? Response.json([]);
}
