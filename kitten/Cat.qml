import QtQuick
Item {
    id: root
    width: snapshot.out ? roamCanvas.width : homeCanvas.width
    height: snapshot.out ? roamCanvas.height : homeCanvas.height
    property string source: ""
    property string fault: ""
    property var engine: null
    signal dragStart()
    signal dragEnd()
    signal action(string command)
    property var catalogue: []
    property int worldWidth: 3440
    property int worldHeight: 860
    property var snapshot: ({})
    property real nowMs: 0
    property var pending: []
    property int draws: 0
    property real scaleFactor: 1.5
    property bool reportedReady: false
    property bool pauseEngine: false
    property real prevPaint: 0
    property var gaps: []
    function send(cmd) {
        pending=pending.concat([cmd]);wake();
    }
    function wake() {
        if (!engine || pending.length || (!pauseEngine && engine.due(nowMs))) {
            if (snapshot.out) roamCanvas.requestPaint(); else homeCanvas.requestPaint()
        }
    }
    function render() {
        try {
            if (!source || !homeCanvas.available || !roamCanvas.available || !layerCanvas.available) return;
            if (!engine) { engine=eval(source)({homeCanvas,roamCanvas,layerCanvas,worldW:worldWidth,worldH:worldHeight});catalogue=engine.catalog; }
            const work = pending; pending=[];
            for(const cmd of work) { engine.send(cmd); if(cmd.action==="appearance") scaleFactor=cmd.scale; }
            const due=engine.due(nowMs);
            if (!pauseEngine) engine.advance(nowMs);
            if(due) { draws++; if(prevPaint>0 && nowMs>prevPaint && gaps.length<12000) gaps.push(nowMs-prevPaint); prevPaint=nowMs; }
            snapshot=engine.inspect();
            reportedReady=true;
        } catch(e) { fault=String(e)+" "+e.stack; }
    }
    Canvas {
        id: homeCanvas
        width: Math.round(118*root.scaleFactor); height:Math.round(128*root.scaleFactor)
        contextType: "2d"; renderStrategy: Canvas.Immediate
        visible:true; opacity:root.snapshot.out ? 0 : 1
        onPaint: root.render()
    }
    Canvas {
        id: roamCanvas
        width:Math.round(260*root.scaleFactor); height:Math.round(230*root.scaleFactor)
        contextType:"2d"; renderStrategy:Canvas.Immediate
        visible:true; opacity:root.snapshot.out ? 1 : 0
        onPaint: if(root.snapshot.out) root.render()
    }
    Canvas {
        id: layerCanvas
        width:roamCanvas.width;height:roamCanvas.height;visible:false
        contextType:"2d";renderStrategy:Canvas.Immediate
    }
    MouseArea {
        anchors.fill:parent
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        onPressed: function(m) { if(m.button===Qt.LeftButton) root.dragStart(); }
        onReleased: function(m) { if(m.button===Qt.LeftButton) root.dragEnd(); }
        onCanceled: root.dragEnd()
        onClicked: function(m) { if(m.button===Qt.RightButton) root.action("recall"); }
        onDoubleClicked: function(m) { if(m.button===Qt.LeftButton) root.action("double-click"); }
    }
}

