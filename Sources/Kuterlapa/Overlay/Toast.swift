import AppKit

/// A short notice apart from the overlay: the mode, the lock, the profile.
/// A small dark pill in the top right corner, where Kuterlapa's overlay
/// shows too, so that all of Kuterlapa is in one place; below the overlay
/// while that shows, so that it never covers a conversation. It fades out
/// by itself.
final class Toast {
    private let panel: NSPanel
    private let icon = NSImageView()
    private let label = NSTextField(labelWithString: "")
    private var hideAt = Date.distantPast

    init() {
        panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 300, height: 56),
                        styleMask: [.nonactivatingPanel, .borderless],
                        backing: .buffered, defer: true)
        panel.level = .statusBar
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
        panel.ignoresMouseEvents = true
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.hidesOnDeactivate = false

        let background = NSVisualEffectView()
        background.material = .hudWindow
        background.appearance = NSAppearance(named: .vibrantDark)
        background.state = .active
        background.wantsLayer = true
        background.layer?.cornerRadius = 28
        background.layer?.masksToBounds = true

        icon.symbolConfiguration = .init(pointSize: 22, weight: .semibold)
        icon.contentTintColor = .white
        label.font = .systemFont(ofSize: 20, weight: .semibold)
        label.textColor = .white
        label.lineBreakMode = .byTruncatingTail

        let row = NSStackView(views: [icon, label])
        row.orientation = .horizontal
        row.alignment = .centerY
        row.spacing = 12
        row.edgeInsets = NSEdgeInsets(top: 14, left: 22, bottom: 14, right: 26)
        row.translatesAutoresizingMaskIntoConstraints = false
        background.addSubview(row)
        NSLayoutConstraint.activate([
            row.leadingAnchor.constraint(equalTo: background.leadingAnchor),
            row.trailingAnchor.constraint(equalTo: background.trailingAnchor),
            row.topAnchor.constraint(equalTo: background.topAnchor),
            row.bottomAnchor.constraint(equalTo: background.bottomAnchor),
        ])
        panel.contentView = background
    }

    /// Shows `text` with an SF Symbol (empty: none) for `seconds`.
    func show(_ text: String, symbol: String, seconds: Double) {
        DispatchQueue.main.async { [self] in
            label.stringValue = text
            icon.image = symbol.isEmpty ? nil : NSImage(systemSymbolName: symbol, accessibilityDescription: nil)
            icon.isHidden = icon.image == nil
            let size = panel.contentView?.fittingSize ?? NSSize(width: 300, height: 56)
            let width = min(max(size.width, 160), 900)
            // The screen the user looks at: the one with the window in front.
            let screen = (NSScreen.main ?? NSScreen.screens.first)?.visibleFrame ?? .zero
            let margin: CGFloat = 12
            let top = ShellCommands.overlay?.shownFrame.map { $0.minY - margin } ?? screen.maxY - margin
            panel.setFrame(NSRect(x: screen.maxX - width - margin, y: max(top - size.height, screen.minY + margin),
                                  width: width, height: size.height), display: true)
            panel.alphaValue = 1
            panel.orderFrontRegardless()
            let until = Date().addingTimeInterval(seconds)
            hideAt = until
            DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { [self] in
                // A newer notice keeps the window.
                guard hideAt == until else { return }
                NSAnimationContext.runAnimationGroup({ context in
                    context.duration = 0.35
                    panel.animator().alphaValue = 0
                }, completionHandler: { [self] in
                    if hideAt == until { panel.orderOut(nil) }
                })
            }
        }
    }
}
