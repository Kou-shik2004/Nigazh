// The viewer-request function of the default (S3) behaviour (frontend design 10, E14; low-level 10 C8). A path whose
// last part has no dot is a page of the app and gets index.html. A dot file, and /server-status, are not pages: 404.
function handler(event) {
  var request = event.request;
  var uri = request.uri;
  if (uri.indexOf("/.") !== -1 || uri === "/server-status") {
    return { statusCode: 404, statusDescription: "Not Found" };
  }
  if (uri.substring(uri.lastIndexOf("/") + 1).indexOf(".") === -1) {
    request.uri = "/index.html";
  }
  return request;
}
