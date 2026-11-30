import Foundation

/// mlem's voice helper in the menu bar (mlem.py), which hears and writes down what is said on this Mac. The app and it
/// talk through the Mac's own notifications: the mic in the page's add row asks it to listen (or stop), for the project
/// picked beside the add box, and it says each change of what it is doing.
enum VoiceHelper {
    static let listenName = Notification.Name("local.mlem.listen")
    static let pingName = Notification.Name("local.mlem.voice-ping")
    static let stateName = Notification.Name("local.mlem.voice-state")
    static let pauseName = Notification.Name("local.mlem.set-pause")

    /// Listen (or stop, when it already is); what is said goes in the project named, else this one (0: the default).
    static func listen(projectID: Int) {
        var asked: [AnyHashable: Any] = [:]
        if projectID > 0 {
            asked["project_id"] = projectID
        }
        Log.say("The mic was clicked: asking the voice helper to listen")
        DistributedNotificationCenter.default().postNotificationName(
            listenName, object: nil, userInfo: asked, deliverImmediately: true)
    }

    /// How long a pause ends what is said; it keeps it, and answers with a state notification carrying it.
    static func setPause(seconds: Double) {
        Log.say("Settings set the pause that ends a recording to \(seconds) seconds")
        DistributedNotificationCenter.default().postNotificationName(
            pauseName, object: nil, userInfo: ["seconds": seconds], deliverImmediately: true)
    }

    /// Ask what it is doing; it answers with a state notification (no answer: it is not running).
    static func askWhatItIsDoing() {
        DistributedNotificationCenter.default().postNotificationName(
            pingName, object: nil, userInfo: nil, deliverImmediately: true)
    }
}
