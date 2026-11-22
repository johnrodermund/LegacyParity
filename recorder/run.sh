#!/usr/bin/env bash
# Runs the recorder inside the OFBiz image. Mounts: /recorder (this folder), /io (scenarios in, results out).
set -euo pipefail

cd /ofbiz
cp /recorder/ParityRecorder.groovy applications/order/src/test/groovy/org/apache/ofbiz/order/test/
cp /recorder/OrderTest.xml applications/order/testdef/
gradle --no-daemon --offline "ofbiz --test component=order --test suitename=ordertests"
