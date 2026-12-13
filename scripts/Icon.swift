import AppKit

// Draw at each target size to keep the caption bars sharp in Finder.
let output = URL(fileURLWithPath: CommandLine.arguments[1])
for points in [16, 32, 128, 256, 512] {
    for scale in 1...2 {
        let n = points * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: n, pixelsHigh: n,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        let t = NSAffineTransform()
        t.scale(by: CGFloat(n) / 1024)
        t.concat()
        let bg = NSBezierPath(roundedRect: NSRect(x: 60,y: 60,width: 904,height: 904), xRadius: 209,yRadius: 209)
        NSGradient(starting:NSColor(red:0.04,green:0.10,blue:0.23,alpha:1),ending:NSColor(red:0.06,green:0.33,blue:0.47,alpha:1))!.draw(in:bg, angle:65)
        NSColor(red:0.26,green:0.95,blue:0.84,alpha:1).setFill()
        for (i,h) in [90,185,330,160,250,125,215,310,105].enumerated() {
            NSBezierPath(roundedRect:NSRect(x:221+i*66,y:619-h/2,width:54,height:h),xRadius:27,yRadius:27).fill()
        }
        NSColor.white.setFill()
        for (x,y,w) in [(221,330,165),(415,330,388),(221,225,360),(610,225,125)] {
            NSBezierPath(roundedRect:NSRect(x:x,y:y,width:w,height:62),xRadius:25,yRadius:25).fill()
        }
        NSGraphicsContext.current = nil
        let filename="icon_\(points)x\(points)"+(scale == 2 ? "@2x" : "")+".png"
        try bitmap.representation(using:.png,properties:[:])!.write(to:output.appendingPathComponent(filename))
    }
}
