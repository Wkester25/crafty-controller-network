// Tells the user when Crafty gave a new server another port than the one asked for.
// Calls next() right away if the port is unchanged, or once the notice is closed.
function show_port_notice(data, next) {
  if (!data.port || data.port === data.requested_port) {
    next();
    return;
  }
  const wrapper = document.getElementById("creation-wrapper");
  bootbox.alert({
    title: wrapper.dataset.portchangedtitle,
    message: wrapper.dataset.portchanged
      .replace("{requested}", Number(data.requested_port))
      .replace("{port}", Number(data.port)),
    callback: next,
  });
}
