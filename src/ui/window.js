/* The DSM window. Everything inside it is a page of its own (index.html), so DSM updates can hardly break it. */
Ext.ns('MirrorDriveManager');
Ext.define('MirrorDriveManager.Instance', {
    extend: 'SYNO.SDS.AppInstance',
    appWindowName: 'MirrorDriveManager.MainWindow',
    constructor: function () { this.callParent(arguments); }
});
Ext.define('MirrorDriveManager.MainWindow', {
    extend: 'SYNO.SDS.AppWindow',
    constructor: function (config) {
        this.callParent([Ext.apply({
            title: 'Mirror Drive Manager', width: 1180, height: 680, minWidth: 860, minHeight: 480,
            resizable: true, maximizable: true, minimizable: true, showHelp: false, layout: 'fit', padding: 0,
            items: [{ xtype: 'box', itemId: 'page', autoEl: { tag: 'iframe', src: '/webman/3rdparty/MirrorDriveManager/index.html?v=@VERSION@', frameborder: 0, title: 'Mirror Drive Manager', style: 'width:100%;height:100%;border:0;display:block' } }]
        }, config)]);
    }
});
