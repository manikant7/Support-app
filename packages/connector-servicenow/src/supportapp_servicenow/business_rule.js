// Tells support-app about a change as soon as it happens. docs/servicenow.md explains how to add
// it. Needs two system properties: support_app.webhook_url and support_app.webhook_secret.
(function executeRule(current, previous) {
  var table = String(current.getTableName());
  var id = String(current.getUniqueValue());
  var event = current.operation() == "delete" ? "deleted" : "changed";
  if (table == "sys_attachment") {
    table = String(current.getValue("table_name"));
    id = String(current.getValue("table_sys_id"));
    event = "changed";
  }
  var body = JSON.stringify({ event: event, table: table, sys_id: id });
  var timestamp = String(Math.floor(new Date().getTime() / 1000));

  // The first exists in the global scope, the second in applications with a scope of their own.
  var encryption =
    typeof GlideCertificateEncryption != "undefined"
      ? new GlideCertificateEncryption()
      : new CertificateEncryption();
  var key = gs.getProperty("support_app.webhook_secret"); // already Base64, as it must be
  var signature = encryption.generateMac(key, "HmacSHA256", timestamp + "." + body);

  var request = new sn_ws.RESTMessageV2();
  request.setEndpoint(gs.getProperty("support_app.webhook_url"));
  request.setHttpMethod("post");
  request.setRequestHeader("Content-Type", "application/json");
  request.setRequestHeader("X-Support-App-Timestamp", timestamp);
  request.setRequestHeader("X-Support-App-Signature", String(signature));
  request.setRequestBody(body);
  // Does not wait. If it fails, support-app finds the change when it next asks for changes.
  request.executeAsync();
})(current, previous);
