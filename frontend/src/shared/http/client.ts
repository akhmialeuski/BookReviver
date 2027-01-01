import { usersCurrentUserApiV1UsersMeGet } from '@/api';
import { client } from '@/api/client.gen';
import { attachCsrfToken } from '@/shared/http/csrf';
import { parseProblem } from '@/shared/http/problem';

/**
 * Configures the generated API client for the browser: cookies, the priority of a read, the CSRF header and error
 * messages.
 *
 * The generated client is never edited, so its behaviour is changed through its interceptors only. The request
 * interceptors send every read at the priority of a picture and add `x-csrftoken` to every mutating request, and the
 * error interceptor turns every failure into a `ProblemError`, so `throwOnError` callers and the TanStack Query hooks
 * all see the same error type.
 */

/**
 * The priority of a read of the API, the one the browser gives a picture.
 *
 * Over HTTP/1.1 the browser opens six connections to the server and gives each free one to the waiting request of the
 * highest priority, and a fetch of the default priority outranks every picture. During a run the reads the changes of
 * the book ask for keep more requests waiting than there are connections, so a picture asked for meanwhile, such as
 * the page of the compare, was sent only once the run was over. At the priority of a picture the two are sent in the
 * order they were asked for.
 */
export const READ_PRIORITY: RequestPriority = 'low';

/**
 * Send a read at the priority of a picture, and a change at the priority of a fetch, ahead of the pictures that wait.
 *
 * @param request The request the generated client built.
 * @returns The request to send.
 */
export function readAtPicturePriority(request: Request): Request {
  return request.method === 'GET' ? new Request(request, { priority: READ_PRIORITY }) : request;
}

/**
 * Add the CSRF header to a request, first asking the server for a token when the browser has none yet.
 *
 * Any GET makes the server set the cookie. The first sign-in or registration is the usual case that has none.
 */
export async function csrfInterceptor(request: Request, cookies: () => string): Promise<Request> {
  if (!attachCsrfToken(request, cookies())) {
    await usersCurrentUserApiV1UsersMeGet({ throwOnError: false });
    attachCsrfToken(request, cookies());
  }
  return request;
}

/**
 * Install the interceptors on the generated client, once, when the application starts.
 *
 * @param cookies Returns the cookies of the page as `document.cookie` does; a parameter so tests can use a fake jar.
 */
export function configureApiClient(cookies: () => string): void {
  client.setConfig({ credentials: 'same-origin' });
  client.interceptors.request.use(readAtPicturePriority);
  client.interceptors.request.use((request) => csrfInterceptor(request, cookies));
  client.interceptors.error.use((error, response) => parseProblem(error, response?.status ?? null));
}
