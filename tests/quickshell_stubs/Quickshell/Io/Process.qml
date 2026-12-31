import QtQuick
import Quickshell

// Answers from QsHarness.processes one event-loop turn after starting.
QtObject {
    id: process

    property var command: []
    property bool running: false
    property QtObject stdout: null
    property QtObject stderr: null

    // Standard input: every line the shell wrote, in order, for a contract
    // to read back. Nothing is sent anywhere. Quickshell 0.3.1 writes to a
    // process whose stdinEnabled was never set, so this does not look at it.
    property bool stdinEnabled: false
    property var written: []

    signal exited(int exitCode, int exitStatus)

    function write(data) {
        process.written = process.written.concat([String(data)]);
    }

    function finish() {
        const reply = QsHarness.answer(process.command);
        if (process.stdout) {
            process.stdout.text = reply.stdout || "";
            process.stdout.streamFinished();
        }
        if (process.stderr) {
            process.stderr.text = reply.stderr || "";
            process.stderr.streamFinished();
        }
        process.running = false;
        process.exited(reply.code || 0, 0);
    }

    onRunningChanged: {
        if (running) {
            QsHarness.record(command);
            Qt.callLater(process.finish);
        }
    }
}
