// A `fetch` that reports how much of the request's body has been sent, for an upload's progress bar (frontend design 4,
// Poster upload). `fetch` itself cannot report it in any browser; `XMLHttpRequest` can. It is passed to one generated
// call, so that call keeps the client's token, its 401 retry and its error type.
export function uploadFetch(onProgress: (percent: number) => void): typeof fetch {
  return async (input, init) => {
    const request = new Request(input, init)
    const body = await request.blob()
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open(request.method, request.url)
      request.headers.forEach((value, name) => xhr.setRequestHeader(name, value))
      xhr.responseType = 'blob'
      xhr.upload.addEventListener('progress', (event) => {
        if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100))
      })
      xhr.addEventListener('load', () => {
        const headers = new Headers()
        for (const line of xhr.getAllResponseHeaders().trim().split('\r\n')) {
          const colon = line.indexOf(':')
          if (colon > 0) headers.append(line.slice(0, colon), line.slice(colon + 1).trim())
        }
        resolve(new Response(xhr.response as Blob, { status: xhr.status, headers }))
      })
      // What `fetch` rejects with when no answer comes, so the app says "offline" the same way.
      xhr.addEventListener('error', () => reject(new TypeError('Failed to fetch')))
      xhr.send(body)
    })
  }
}
