# The shader rebuild fixture must follow the input source

The Network Sphere contract uses a fake qsb to check that the manifest
judge compares bytes even when another version reports the result. The
fake returned the sphere package for every compile. Adding the Guardian
turned the successful comparison red because the fake gave the manifest
judge the wrong shader for the new source.

Use the input source to select its corresponding committed package. The
success fixture now reproduces each requested package and the failure
fixture changes the resulting bytes. The real qsb rebuild still checks
every source and package in the manifest.
