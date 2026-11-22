# OFBiz at a pinned commit, with demo data loaded. Loading in a layer gives every run the same clean database.
FROM gradle:9.8.2-jdk17

ARG OFBIZ_COMMIT=ed7d8095d378beb8f81285f69e8890bb8bc1fd74

WORKDIR /ofbiz
RUN git init -q . \
 && git fetch -q --depth 1 https://github.com/apache/ofbiz-framework.git "$OFBIZ_COMMIT" \
 && git checkout -q FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "$OFBIZ_COMMIT"

# testClasses: so a run without network has everything it compiles against.
RUN gradle --no-daemon loadAll testClasses
